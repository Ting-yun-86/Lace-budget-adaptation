"""All network, project credentials and benchmark solvers are replaced by fixtures."""
from concurrent.futures import Future
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from design import rehearsal as design, proposal_space as space
from design.graded_bridge import rule_id
from scripts import rehearsal_api as api, rehearsal_panel as panel
from scripts.graded_cell import identity
from scripts.rehearsal_report import tables
from scripts.rehearsal_public import check as recheck
from src.m1 import fingerprint

CONFIG = panel.load(Path(__file__).resolve().parents[1]/'configs/graded/rehearsal-v1.json')
PROTOCOL = panel.load(panel.pilot.PROTOCOL)
APPROVED = dict(scope='rehearsal-only-v1.1', verified_by='user',
                user_confirmed_project_budget=True, requires_pilot=True, formal_sample=False,
                project_key_location='repository_ignored_local_file', model=api.MODEL,
                max_total_usd_micros=100000, max_generation_requests=6, automatic_retries=0)


def response(payload, n=1):
    return dict(model=api.MODEL, id='fixture-%d'%n, store=False, service_tier='default',
                status='completed', usage=dict(input_tokens=1200, output_tokens=100,
                total_tokens=1300, input_tokens_details=dict(cached_tokens=1000)),
                output=[dict(type='message', role='assistant', status='completed',
                        content=[dict(type='output_text', text=payload.decode())])])


def fake_run(task):
    def chosen(h):
        start = 21+int(h[:4], 16)%106
        return list(range(start, start+74))
    rs = []
    probe = None
    key = task['rule']
    for i in range(20):
        m = [v+179*i for v in chosen(key)]
        if i==0 and task['parent'] and chosen(task['parent'])!=m:
            probe = dict(t=1, stage='M', pool=list(range(21,200)),
                         parent_ids=chosen(task['parent']), child_ids=m)
        rs.append(dict(t=i+1, active={}, wait_before=i, m_ids=m, e_ids=m[:14],
                       m_pass=m[:15], balance=dict(k=14, choice=True), generation=dict(fallback=0),
                       ticks=120+144*(i+1), raw_hv=1., hits=1, rho=[0,1], feasible=i+1,
                       archive_size=1))
    r = dict(task=task, role=task['role'], status='completed', replay_verified=True,
             formal_sample=False, generation_requests=0, training_seed=task['seed'],
             independent=dict(max_hv_abs_error=0., feasible_count=20),
             initial_design='0'*64, parameters_sha256=key, initial_hv=0., raw_hv=1., Q=None,
             logical=dict(F=3600,M=1500,E=300), C=600, ticks=3000, first_feasible_C=52.8,
             checkpoints=[dict(C=c,HV=1.) for c in (60,150,300,450,600)],
             fits=20, training_s=1.0)
    return r, dict(probe=probe, rounds=rs, initial_hv=0.)


def sample(index=0):
    return [fake_run(panel.task_spec(PROTOCOL,'gpt','development',index+1,i,space.SEEDS[index],None)[0])
            for i in range(4)]


class RehearsalTests(unittest.TestCase):
    def test_actual_frozen_controller_with_synthetic_readings(self):
        import random
        from design.graded_sampling import initial_points
        p=PROTOCOL
        class Forecast:
            def predict(self, handle, points):
                return [pt[2 if handle=='M' else 5]*2-1 for pt in points]
        def one(rule,parent):
            policy=panel.GradedController(p,123,'frozen',role='synthetic',frozen=space.encode(rule),
                parent=space.encode(parent) if parent else None)
            rng=random.Random(212)
            pts={i:list(pt) for i,pt in enumerate(initial_points(123),1)}
            pts.update({i:[rng.random() for _ in range(10)] for i in range(21,200)})
            vals=(pts, {i:[pt[0],pt[1]] for i,pt in pts.items()}, {i:1. for i in range(1,21)}, {i:1. for i in range(1,21)})
            mem=dict(t=1,rounds=[],active={'M':'M','E':'E'},probe=None,fresh=[],generation={})
            policy._pick_m(mem,vals,Forecast())
            mem['committed_m']=dict(mem.pop('batch'),committed=74)
            vals[2].update({i:-1. for i in mem['plan']['m_ids']})
            policy._pick_e(mem,vals)
            return mem['probe'],mem['open']
        a=space.SEEDS[1]
        _,ref=one(a,None)
        for b in [dict(a,M=[2,2,1,1,2,0]),dict(a,E=[0,3,1,2,2,0]),dict(a,E=dict(field='progress',quarter=2,lo=[0,3,1,2,2,0],hi=a['E']))]:
            q,r=one(b,a)
            stage='M' if a['M']!=b['M'] else 'E'
            self.assertEqual(q['stage'],stage)
            field=stage.lower()+'_ids'
            self.assertEqual(q['parent_ids'],ref[field])
            self.assertEqual(q['child_ids'],r[field])
            self.assertNotEqual(set(q['parent_ids']),set(q['child_ids']))
            self.assertEqual(len(q['pool']),179 if stage=='M' else 74)

    def test_scope_cap_fail_closed(self):
        self.assertEqual(panel.checks(CONFIG, PROTOCOL, APPROVED), 16000)
        for field, value in [('max_generation_requests',7), ('model','unknown'),
                             ('reserve_per_request_usd_micros',1000), ('max_output_tokens',2048),
                             ('store',True), ('formal_sample',True), ('max_solves',89)]:
            with self.assertRaises(ValueError):
                panel.checks(CONFIG|{field:value}, PROTOCOL, APPROVED)
        for key in ('requires_pilot','user_confirmed_project_budget'):
            with self.assertRaises(ValueError):
                panel.checks(CONFIG, PROTOCOL, APPROVED|{key:False})
        with TemporaryDirectory() as tmp, patch.object(
                panel.pilot,'PANEL',Path(tmp)/panel.pilot.PANEL.name):
            with self.assertRaisesRegex(ValueError,'pilot_incomplete'):
                panel.bind_pilot(CONFIG, PROTOCOL)

    def test_prompt_is_whitelisted_and_split_is_strict(self):
        rows = sample()
        rows[0][0]['injected'] = 'private-text'
        body = design.request(CONFIG, PROTOCOL, space.SEEDS[0], rows, sample(1), 2)
        for s in (b'MW7', b'LIRCMOP1', b'4101', b'private-text', b'm_ids',
                  b'mock_test', b'raw_hv', b'RHS-', b'prior_response_id'):
            self.assertNotIn(s, body)
        doc = json.loads(body)
        self.assertFalse(doc['store'])
        self.assertTrue(doc['text']['format']['strict'])
        self.assertIn('stump', design.schema()['$defs'])
        self.assertEqual(design.feedback(PROTOCOL, rows),
                         [dict(U=.25, m=600, hits=40, e=560, strict=40)]*2)
        for wrong in [rows[:3], rows[::-1], rows+rows]:
            with self.assertRaises(ValueError):
                design.feedback(PROTOCOL, wrong)
        with self.assertRaisesRegex(ValueError,'wrong_or_repeated_leader'):
            design.request(CONFIG, PROTOCOL, space.SEEDS[0], rows, rows, 2)
        for role in ['PIL','mock_validation','mock_test']:
            bad = sample(1)
            bad[1][0]['task']['role'] = role
            with self.assertRaisesRegex(ValueError,'feedback_role'):
                design.request(CONFIG, PROTOCOL, space.SEEDS[0], rows, bad, 2)
        cross = sample(1)
        cross[0][0]['task']['arm'] = 'mutation'
        with self.assertRaisesRegex(ValueError,'feedback_role'):
            design.request(CONFIG, PROTOCOL, space.SEEDS[0], rows, cross, 2)
        for field, bad in [('Q',1),('formal_sample',True),('replay_verified',False),
                           ('status','unresolved'),('raw_hv',float('nan'))]:
            with self.assertRaises(ValueError):
                design.utility(rows[0][0]|{field:bad})

    def test_edit_space_and_ranking(self):
        p = space.SEEDS[1]
        for edits in space.neighborhood(p).values():
            for candidates in edits.values():
                payload = min(candidates)
                status, child = design.classify(p, payload, {})
                self.assertEqual(status['status'],'accepted')
                self.assertEqual(status['child'],rule_id(child))
                self.assertEqual(design.classify(p, payload, {rule_id(child)})[0]['status'],
                                 'duplicate')
        for payload in [None, space.encode(p), b'{"M":[],"M":[]}', b'{}', b'no']:
            self.assertEqual(design.classify(p,payload,{})[0]['status'],'invalid')
        rows = {h:sample() for h in panel.STARTS}
        self.assertEqual(design.ranking(panel.STARTS, rows)[0], rule_id(p))
        rows[rule_id(space.SEEDS[0])][1][0]['raw_hv'] = 1.000002
        self.assertEqual(design.ranking(panel.STARTS, rows)[0], rule_id(space.SEEDS[0]))

    def test_private_receipt_accounting(self):
        payload = space.encode(space.SEEDS[0])
        data = response(payload)
        out, bill = api.extract(data, CONFIG)
        self.assertEqual(out, payload)
        self.assertEqual(bill['estimated_usd_nano'], 675000)
        for bad in [dict(output=[]),dict(status='incomplete'),dict(output=[dict(type='refusal')])]:
            self.assertEqual(api.extract(data|bad,CONFIG), (None,bill))
        for bad in [dict(usage={}),dict(store=True),dict(service_tier='priority'),
                    dict(model='other'),dict(usage=dict(input_tokens=12001,output_tokens=0,
                                                       total_tokens=12001))]:
            with self.assertRaises(ValueError):
                api.extract(data|bad,CONFIG)

    def test_unknown_transport_is_irrevocable(self):
        rows = sample()
        body = design.request(CONFIG, PROTOCOL, space.SEEDS[0], rows, sample(1), 1)
        ticket = api.ticket(CONFIG, 1, 'a'*64, body)
        with self.assertRaises(ValueError):
            api.ticket(CONFIG, 7, 'a'*64, body)
        calls = []
        def fail(key, msg):
            calls.append(msg)
            raise OSError('simulated')
        with TemporaryDirectory() as temp:
            folder = Path(temp).resolve()/'call-01'
            for _ in range(2):
                with self.assertRaises(ValueError):
                    api.submit(folder, ticket, body, send=fail, credentials=lambda:None)
            self.assertEqual(calls,[body])
            self.assertTrue((folder/'reserved.json').is_file())
            self.assertTrue((folder/'unresolved.json').is_file())
            with self.assertRaises(ValueError):
                api.read_slot(folder, ticket, CONFIG)

    def test_first_changed_purchase_needs_identical_prefix(self):
        a = sample()[0][1]
        b = deepcopy(a)
        self.assertIsNone(panel.first_change(a,b))
        b['rounds'][1]['m_ids'][-1] = 999
        with self.assertRaisesRegex(ValueError,'unverified_probe'):
            panel.first_change(a,b)

    def test_full_two_arm_replay_with_mocked_solvers_and_no_network(self):
        actual_submit = api.submit
        requests = []
        solves = []
        def fake_send(_, body):
            i = len(requests)+1
            requests.append(body)
            parent = json.loads(json.loads(body)['input'].splitlines()[-1])['parent']
            payload = b'{}' if i==3 else design.mutation(parent,123456,i)
            return 200, response(payload,i)
        def simulated(folder, ticket, body):
            actual_submit(folder, ticket, body, send=fake_send, credentials=lambda:None)
        def read(folder, release, task, policy, *, deep):
            identity(release, task, policy)
            return (*fake_run(task), dict(task_id=task['task_id'], elapsed_s=1.,
                                           ledger_sha256=fingerprint(task)))
        class Local:
            def __init__(self, **kwargs):
                pass
            def __enter__(self):
                return self
            def __exit__(self, *args):
                pass
            def submit(self, func, release, task, policy):
                solves.append(task['task_id'])
                folder = home/task['task_id']
                folder.mkdir()
                panel.write_once(folder/'seal.json', {})
                if task['role']=='mock_validation':
                    assert (home/'finalists.json').is_file()
                if task['role']=='mock_test':
                    assert (home/'delivery.json').is_file()
                future = Future()
                future.set_result({})
                return future
        release = dict(source_sha='fixture', approval_sha256=fingerprint(APPROVED),
                       formal_sample=False, roles=list(design.ROLES),
                       protocol_sha256=CONFIG['protocol_sha256'])
        with TemporaryDirectory() as temp:
            home = Path(temp).resolve()
            approval = home/'approval.json'
            panel.write_once(approval, APPROVED)
            panel.write_once(home/'release.json', release)
            with (patch.object(panel,'HOME',home), patch.object(panel,'APPROVAL',approval),
                  patch.object(panel,'release_data',return_value=release),
                  patch.object(panel,'clean'), patch.object(panel,'read_cell',side_effect=read),
                  patch.object(panel,'ProcessPoolExecutor',Local),
                  patch.object(api,'submit',side_effect=simulated), patch('builtins.print')):
                def run(**kwargs):
                    b = panel.Block(CONFIG,PROTOCOL,**kwargs)
                    # Only the test fixture places a fake approval inside its own block.
                    b.files.add('approval.json')
                    return b.run()
                for gen in range(1,4):
                    with self.assertRaises(panel.AwaitingGeneration):
                        run(advance=True)
                    self.assertEqual(len(requests),2*(gen-1))
                    run(propose=gen)
                    run(propose=gen)
                    self.assertEqual(len(requests),2*gen)
                out = run(advance=True)
                self.assertFalse((home/'decision.json').exists())
                self.assertEqual(out,run(deep=True))
                self.assertTrue((home/'decision.json').is_file())
                self.assertTrue(out['verdict']['passed'])
                self.assertLessEqual(out['completed'],84)
                self.assertEqual(len(solves),len(set(solves)))
                self.assertEqual(len(solves),out['completed'])
                self.assertEqual(len(requests),6)
                with self.assertRaises(ValueError):
                    run(propose=2)
                b = panel.Block(CONFIG,PROTOCOL)
                b.files.add('approval.json')
                self.assertEqual(b.run(),out)
                public = tables(b)
                self.assertEqual(len(public['cells']),len(solves))
                self.assertEqual(len(public['proposals']),12)
                self.assertEqual(recheck(public,out,CONFIG,PROTOCOL),
                                 {'gpt':.25,'mutation':.25})
                altered = deepcopy(public)
                altered['usage'][1]['input_tokens'] += 1
                with self.assertRaises(ValueError):
                    recheck(altered,out,CONFIG,PROTOCOL)
                altered = deepcopy(public)
                altered['proposals'][0]['parent_sha256'] = '0'*64
                with self.assertRaises(ValueError):
                    recheck(altered,out,CONFIG,PROTOCOL)
                self.assertNotIn('m_ids',json.dumps(public))
                self.assertNotIn('fixture-',json.dumps(public))
                (home/'call-01'/'response.json').write_text('{}',encoding='utf-8')
                with self.assertRaisesRegex(ValueError,'changed_response'):
                    run(deep=True)
