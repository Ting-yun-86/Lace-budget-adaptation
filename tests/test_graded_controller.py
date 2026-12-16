"""Exercise the real state machine without a benchmark or a trained network."""
import json
import random
import sqlite3
import tempfile
import unittest
from pathlib import Path

from design import graded_controller as ctl
from design import proposal_space as space
from design.graded_sampling import initial_points
from scripts.eng_panel import PLAN
from scripts.graded_audit import model_digest, slice_area
from scripts.graded_recovery import fault_at
from scripts.graded_replay import ForecastTape, pilot_record
from scripts.read_sealed import open_sealed
from src.m1 import ProblemSpec, encode
from src.m3_contracts import command, json_memory
from src.m3_metrics import hypervolume

PLAN_DATA = json.loads((PLAN/'protocol.json').read_bytes())
SPEC = ProblemSpec('constant','v1')


class Simulation:
    """The first 370 M results fail. All later arrivals pass and queue up."""
    def __init__(self, policy):
        self.view = dict(points=[],snapshot='s1',models=[],previous=None)
        self.lookup = {}
        self.active = {}
        self.batches = []
        self.predictions = []
        self.policy = policy
        self.shots = 1
        for x in initial_points(policy.seed):
            self.point(x,dict(F=[1.,1.],M=[1.],E=[1.]))

    def point(self,x,values):
        if tuple(x) in self.lookup:
            raise ValueError('repeated')
        row = dict(point_id='point_%06d'%(len(self.lookup)+1),x=x,
                   mask={g:g in values for g in 'FME'},values=values)
        self.view['points'].append(row)
        self.lookup[tuple(x)]=row

    def predict(self, alias, points):
        if alias not in self.active.values() or not 1<=len(points)<=1024:
            raise ValueError('unknown_model')
        self.predictions.append(len(points))
        return [0.]*len(points)

    def execute(self, cmd, t):
        typ = cmd['type']
        models = self.view['models']
        if typ=='FIT':
            if cmd['snapshot']!=self.view['snapshot'] or not t%2:
                raise ValueError('fit_schedule')
            alias = 'm'+str(len(models)+1)
            models.append(dict(group=cmd['group'],model=alias,kind='constant',mode='independent'))
            return dict(status='registered',model=alias)
        if typ=='ACTIVATE':
            self.active[models[-1]['group']]=cmd['model']
            return dict(status='activated')
        g = cmd['group']
        self.batches.append((t,g,len(cmd['points'])))
        for x in cmd['points']:
            if g=='F':
                self.point(x,dict(F=[x[0],1-x[0]]))
                continue
            p = self.lookup[tuple(x)]
            if p['mask'][g] or (g=='E' and p['values']['M'][0]>0):
                raise ValueError('purchase')
            p['mask'][g]=True
            p['values'][g]=[1. if g=='M' and t<6 else 0.]
        self.shots+=1
        self.view['snapshot']='s'+str(self.shots)
        return dict(status='evaluated',group=g,executed_count=len(cmd['points']),terminal=False)

    def run(self):
        spec=SPEC.__dict__
        rng=random.Random(0)
        m=self.policy.initialize(spec,self.view,None,rng)
        for _ in range(185):
            cmd,m=self.policy.step(spec,self.view,None,json_memory(m),self,rng)
            cmd=command(cmd,SPEC)
            if cmd['type']=='STOP':
                self.policy.finalize(self.view['points'],m)
                return m
            self.view['previous']=self.execute(cmd,m['t'])
        raise ValueError('unbounded')


class TestController(unittest.TestCase):
    def test_constant_fit_has_no_worker_and_neural_must_have_one(self):
        from types import SimpleNamespace
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript('CREATE TABLE m2_models(id); CREATE TABLE m2_fits(result,seconds,steps);'
                         "INSERT INTO m2_models VALUES('a');")
        db.execute('INSERT INTO m2_fits VALUES(?,0,0)',(encode(dict(model_id='a',status='registered')),))
        value=dict(kind='constant',constant=1.)
        model=SimpleNamespace(db=db,model=lambda key:value.copy())
        self.assertEqual(len(model_digest(model)),64)
        db.execute('UPDATE m2_fits SET steps=100,seconds=1.0')
        with self.assertRaisesRegex(ValueError,'constant_fit'):
            model_digest(model)
        value=dict(kind='neural',steps=100)
        with self.assertRaisesRegex(ValueError,'worker_duration'):
            model_digest(model)
        self.assertEqual(len(model_digest(SimpleNamespace(db=db,model=lambda k:value|dict(
            worker_seconds=.5)))),64)

    def test_independent_area(self):
        data=[(.5,1.5),(1.,1.),(1.,1.),(1.,1.5),(1.5,.5),(2.,0.),(0.,3.)]
        self.assertEqual(slice_area(data),1.5)
        self.assertEqual(slice_area([]),0.)
        self.assertEqual(slice_area([(2.,0.),(.5,3.)]),0.)
        rng=random.Random(21)
        for n in range(1,45):
            points=[(rng.random()*3,rng.random()*3) for _ in range(n)]
            self.assertAlmostEqual(slice_area(points), hypervolume(points,[2.,2.]),places=13)

    def test_debt_delayed_service_and_full_rollover(self):
        sim=Simulation(ctl.GradedController(PLAN_DATA,3101,'G00'))
        mem=sim.run()
        rounds=mem['rounds']
        self.assertEqual([len(x['m_ids']) for x in rounds],[74]*20)
        self.assertEqual([len(x['e_ids']) for x in rounds[:7]],[0]*5+[74,24])
        self.assertEqual([b for b in sim.batches if b[1]=='E'][:3],
                         [(6,'E',64),(6,'E',10),(7,'E',24)])
        self.assertTrue(all(x['e_ids']==x['shadow_e'] for x in rounds[:6]))
        self.assertEqual(rounds[-1]['balance']['waiting'],74*15-280)
        self.assertEqual(len(sim.view['points']),3600)
        self.assertEqual(len(sim.view['models']),20)
        self.assertEqual(sum(len(x['e_ids']) for x in rounds),280)
        self.assertTrue(all(r['generation']['sources']==[45,67,67] for r in rounds))
        self.assertTrue(all(r['rho']==[0,1] for r in rounds))
        self.assertEqual(len(sim.predictions),40)

    def test_controller_id_and_scope(self):
        a=ctl.GradedController(PLAN_DATA,3101,'G00')
        b=ctl.GradedController(PLAN_DATA,3101,'G01')
        self.assertNotEqual(a.source,b.source)
        with self.assertRaisesRegex(ValueError,'pilot_seed'):
            ctl.GradedController(PLAN_DATA,4201,'G11')
        with self.assertRaisesRegex(ValueError,'proposal_scope'):
            ctl.GradedController(PLAN_DATA,3101,'frozen',frozen=space.encode(space.SEEDS[0]))
        with self.assertRaisesRegex(ValueError,'comparison_role'):
            ctl.GradedController(PLAN_DATA,4201,'frozen',role='mock_validation',
                                 frozen=space.encode(space.SEEDS[0]),parent=space.encode(space.SEEDS[0]))
        view=Simulation(a).view
        mem=a.initialize(SPEC.__dict__,view,None,None)
        with self.assertRaisesRegex(ValueError,'controller_identity'):
            b.step(SPEC.__dict__,view,None,mem,None,None)
        with self.assertRaisesRegex(ValueError,'controller_identity'):
            a.step(SPEC.__dict__,view,dict(),mem,None,None)

    def test_masks_and_duplicate_objectives(self):
        f={1:[1,1],2:[1,1],3:[1,2],4:[.5,1.5],5:[0,0]}
        self.assertEqual(ctl.archive_ids(f,{i:0 for i in f},{i:0 for i in range(1,5)}),[1,2,4])
        sim=Simulation(ctl.GradedController(PLAN_DATA,3101,'G00'))
        sim.point([0.]*10,dict(F=[1,1],M=[1],E=[0]))
        with self.assertRaisesRegex(ValueError,'e_without_pass'):
            ctl.unpack(sim.view)
        sim.view['points'][-1]['mask']['E']=False
        with self.assertRaisesRegex(ValueError,'graded_mask'):
            ctl.unpack(sim.view)

    def test_tape_rejects_changes_and_extra_prediction(self):
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.execute('CREATE TABLE m3_predictions(seq,n,payload,result,state)')
        db.execute("INSERT INTO m3_predictions VALUES(7,1,?,'[0.2]','committed')",
                   (encode(['h',[[0.1]]]),))
        a=ForecastTape(db)
        a.step(7)
        with self.assertRaisesRegex(ValueError,'transcript_drift'):
            a.predict('h',[[0.2]])
        b=ForecastTape(db)
        b.step(7)
        self.assertEqual(b.predict('h',[[0.1]]),[0.2])
        with self.assertRaisesRegex(ValueError,'prediction_not_purchased'):
            b.predict('h',[[0.1]])
        db.execute("UPDATE m3_predictions SET state='pending'")
        with self.assertRaisesRegex(ValueError,'open_prediction'):
            ForecastTape(db)

    def test_sealed_input_required(self):
        with tempfile.TemporaryDirectory() as dest:
            with self.assertRaisesRegex(ValueError,'missing_ledger'),open_sealed(dest):
                pass
            f=Path(dest)/'ledger.sqlite'
            f.write_bytes(b'')
            with self.assertRaisesRegex(ValueError,'ledger_hash'),open_sealed(dest,'0'*64):
                pass
            f.with_suffix('.sqlite-wal').write_bytes(b'uncommitted')
            with self.assertRaisesRegex(ValueError,'unclosed_ledger'),open_sealed(dest):
                pass

    def test_fault_boundaries(self):
        self.assertFalse(fault_at('e',dict(type='FIT',group='E'),3))
        self.assertTrue(fault_at('e',dict(type='EVALUATE',group='E'),3))
        self.assertTrue(fault_at('activation',dict(type='ACTIVATE'),1))
        self.assertFalse(fault_at('m64',dict(group='M',points=[0]*10),1))
        self.assertTrue(fault_at('stop',dict(type='STOP'),20))

    def test_pilot_record_only_releases_proper_shadow(self):
        r=dict(t=1,m_pass=[],e_ids=[],raw_hv=0,shadow_e=[])
        base=dict(status='completed',initial_design='1'*64,replay_verified=True)
        trace=dict(initial_hv=0,rounds=[r])
        for k in PLAN_DATA['PIL']['arms']:
            row=pilot_record(dict(problem='MW7',seed=3101,group=k),base,trace)
            self.assertEqual('shadow_e' in row['rounds'][0],k=='G00')
