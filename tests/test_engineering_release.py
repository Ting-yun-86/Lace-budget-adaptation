"""Test the planned counts without reading benchmark labels or opening gates."""
import json
import random
import unittest

from configs.m3 import engineering_controller as controller
from scripts import eng_panel as panel, eng_release as launch
from src.m1 import fingerprint
from src.m3_isolated import validate_source


class Tools:
    def predict(self,model,points):
        return [x[0] for x in points]


def trace(task):
    aware = task['access']=='A1'
    rng = random.Random(101)
    state = controller.initialize({},None,None,rng)
    obs = dict(previous=None, points=[], snapshot='snapshot_000001')
    spec = dict(dimension=10)
    rows = {}
    counts = {g:20 for g in 'FME'}
    fits, command_hashes = 0, []
    for _ in range(180):
        view = {g:dict(remaining=task['budgets'][g]-counts[g]) for g in 'FME'}
        command, state = controller.step(spec,obs,view if aware else None,state,Tools(),rng)
        command_hashes.append(fingerprint([command,state,rng.getstate()]))
        if command['type']=='STOP':
            return counts, fits, command_hashes, None
        if command['type']=='FIT':
            fits += 1
            obs['previous']={'model': 'model_%06d'%fits}
        if command['type']!='EVALUATE':
            continue
        group = command['group']
        points = command['points']
        if not 1<=len(points)<=64:
            raise AssertionError('batch size')
        k = min(len(points),view[group]['remaining'])
        for x in points[:k]:
            key = tuple(x)
            if group=='F':
                rows[key] = dict(x=x,values={},mask={'M':False})
            row = rows[key]
            if group in row['values'] or (group=='E' and not row['mask']['M']):
                raise AssertionError('non-fresh or unordered')
            row['values'][group]=[x[0]-0.5] if group!='F' else x[:2]
            row['mask'][group]=True
            counts[group]+=1
        obs['points']=list(rows.values())
        if k<len(points):
            return counts,fits,command_hashes,k
    raise AssertionError('unbounded controller')


class Engineering(unittest.TestCase):
    def test_blind_prefixes_and_budget_aware_full_schedule(self):
        tasks = panel.matrix()
        self.assertEqual(len(tasks),24)
        validate_source(panel.CONTROLLER.read_text(encoding='utf8'))
        blind = []
        for task in launch.group_tasks('eng01').values():
            outcome = panel.expectation(task)
            counts,fits,commands,cut=trace(task)
            self.assertEqual((counts,fits,cut is not None),
                             (outcome['counts'],outcome['fits'],outcome['clipped']))
            if task['access']=='A0':
                blind.append(commands)
                self.assertEqual(cut, {150:6,300:32,600:None}[task['budgets']['E']])
        self.assertTrue(all(v==blind[-1][:len(v)] for v in blind))

    def test_authorization_checks_commit_environment_and_budget(self):
        cfg = dict(mode='engineering-integration',matrix=True,pilot=False,generation=False,count=24,
                   phase='ENG',controller_sha256='controller',run_matrix_sha256='schedule',
                   protocol_sha256='protocol',parent_sha='old')
        release = dict(source_sha='new',implementation='controller',schedule_sha256='schedule',
                       protocol_sha256='protocol')
        env = dict(GITHUB_EVENT_NAME='push',GITHUB_REF=launch.BRANCH,GITHUB_REPOSITORY=launch.REPO,
                   GITHUB_RUN_ATTEMPT='1',GITHUB_SHA='new',LACE_PREDECESSOR='old')
        launch.check_request(cfg,release,env)
        for key in env:
            self.assertRaises(ValueError,launch.check_request,cfg,release,env|{key:'unexpected'})
        for key in cfg:
            self.assertRaises(ValueError,launch.check_request,cfg|{key:None},release,env)

    def test_actual_request_binds_files(self):
        cfg = json.loads(launch.REQUEST.read_bytes())
        if cfg['matrix']:
            self.assertEqual(cfg['controller_sha256'], panel.file_digest(panel.CONTROLLER))
            self.assertEqual(cfg['run_matrix_sha256'], panel.file_digest(panel.PLAN/'run_matrix.csv'))
            self.assertEqual(cfg['protocol_sha256'], panel.file_digest(panel.PLAN/'protocol.json'))
        self.assertFalse(cfg['generation'] or cfg['pilot'])
