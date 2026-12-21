import json
from unittest import TestCase
from unittest.mock import patch

from design.graded_equal_cost import EqualCost
from design.graded_pressure_timing import PressureTiming, MODES, enabled
from design.proposal_space import SEEDS, encode
from scripts import graded_timing as gt, graded_timing_panel as panel
from test_graded_equal_cost_controller import Capture, PLAN_DATA


def empty_panel():
    rows, old = [], []
    for j in gt.jobs():
        data = dict(zip(gt.KEY,j,strict=True))
        data.update(F=3600,M=1500,E=20,C=320.,fits=20,initial_feasible=0,initial_hv=0.,
                    feasible=0,first_feasible_C=None,U=0.,max_hv_error=0.,m_pass=0,
                    strict=0,hits=0,early_rounds=9,eligible_late=11,
                    active_late=11*MODES[j[4]][1])
        for c in gt.TARGETS:
            m = 5*c-100
            t = next(t for t in range(1,21) if 20+sum(gt.SIZES[:t])>=m)
            for name,v in zip(gt.POINT,(20+179*t,m,20,0,0.,0),strict=True):
                data[f'{name}_C{c}'] = v
        rows.append({k:data[k] for k in gt.FIELDS})
        if j[-1]:
            old.append(dict(task_id=j[0],arm='GG',e_hit=0))
    edges = [dict(zip(gt.EDGE,(*key,a,b,None,None,None),strict=True))
             for key in gt.grid() for a,b in gt.CONTRASTS]
    return rows,edges,old


class PressureTimingTests(TestCase):
    def test_one_release_and_no_reused_jobs(self):
        cfg = gt.config()
        jobs = list(gt.jobs())
        self.assertEqual(len({x[0] for x in jobs}),192)
        self.assertEqual(sum(x[-1] for x in jobs),48)
        schedule = panel.schedule(SEEDS[0])
        self.assertEqual([t['task_id'] for t,_ in schedule],[j[0] for j in jobs if not j[-1]])
        self.assertEqual(len(schedule),144)
        self.assertEqual({t['arm'] for t,_ in schedule},{'GG'})
        self.assertEqual(len({p.source for _,p in schedule}),72)
        with patch.object(gt,'CFG') as path:
            path.read_bytes.return_value = json.dumps(cfg | dict(primary=300)).encode()
            with self.assertRaisesRegex(ValueError,'timing_design'):
                gt.config()

    def test_no_switch_mid_batch(self):
        self.assertTrue(enabled('early',749))
        self.assertFalse(enabled('early',750))
        self.assertFalse(enabled('late',749))
        self.assertTrue(enabled('late',750))
        rule = encode(SEEDS[1])
        paths = {}
        for mode in MODES:
            policy = PressureTiming(PLAN_DATA,4601,rule,mode,role='synthetic')
            sim = Capture(policy,'empty')
            paths[mode] = sim.run()['rounds']
            self.assertEqual([bool(r['rho'][0]) for r in paths[mode]],
                             [MODES[mode][0]]*9 + [MODES[mode][1]]*11)
            for tick in (750,1500,1600):
                self.assertIn(tick, [x for x,_ in sim.events])
            self.assertEqual(policy.pressure,MODES[mode][0])
        for mode in ('off','on'):
            ctl = EqualCost(PLAN_DATA,4601,rule,mode=='on',role='synthetic')
            self.assertEqual(paths[mode],Capture(ctl,'empty').run()['rounds'])
        self.assertEqual(paths['off'][:9],paths['late'][:9])
        self.assertEqual(paths['on'][:9],paths['early'][:9])
        with self.assertRaisesRegex(ValueError,'equal_cost_only'):
            PressureTiming(PLAN_DATA,4601,rule,'off',role='mock_test')

    def test_reversal_algebra_and_zero_area_success(self):
        def row(u,v,hit):
            return dict(U_C150=u,U_C300=v,U_C320=v,feasible_C150=hit)
        group = dict(off=row(0.,.375,0),on=row(.125,.25,1),
                     late=row(0.,.25,0),early=row(.125,.5,1))
        x = gt.changes(group)
        self.assertEqual((x['swing'],x['carry'],x['on_early']),(-.25,0.,-.25))
        self.assertEqual((x['new_success'],x['existing']),(-.375,.125))
        self.assertEqual(x['interaction'],-.125)
        group['off']['feasible_C150'] = 1
        self.assertEqual(gt.changes(group)['existing'],-.25)

    def test_balanced_empty_panel_and_rejected_tampering(self):
        rows,edges,old = empty_panel()
        with patch.object(gt,'read_table',return_value=old):
            paired,stats = gt.analyze(rows,edges)
            self.assertEqual(len(paired),48)
            for g in gt.COHORTS:
                self.assertEqual(stats[g]['overall']['signs']['d320'],[0,24,0])
                self.assertEqual(stats[g]['positive_to_negative'],0)
            self.assertEqual(gt.totals(rows)['C'],320*144)
            with self.assertRaisesRegex(ValueError,'size'):
                gt.validate(rows[:-1],edges)
            with self.assertRaisesRegex(ValueError,'paid'):
                gt.validate([rows[0]|dict(M_C320=1499)]+rows[1:],edges)
            with self.assertRaisesRegex(ValueError,'late_rounds'):
                gt.validate([rows[0]|dict(active_late=1)]+rows[1:],edges)
            edges[2].update(first_t=1,before_ticks=120,replaced=1)
            with self.assertRaisesRegex(ValueError,'edge_phase'):
                gt.validate(rows,edges)

    def test_late_difference_requires_correct_switch_and_shared_prefix(self):
        def trace():
            return dict(initial_hv=0.,rounds=[dict(t=t,m_ids=[t],e_ids=[],m_pass=[],
                        balance={},wait_before=0,generation={},m_leaf=[],e_leaf=[],rho=[0,1],
                        hits=0,feasible=0,raw_hv=0.,archive_size=0,ticks=120+sum(gt.SIZES[:t]))
                        for t in range(1,21)])
        key = ('original','MW7',4501)
        left,right = trace(),trace()
        paths = {(*key,'late'):left,(*key,'off'):right}
        left['rounds'][9].update(m_ids=[400],rho=[1,2])
        self.assertEqual(panel.edge(key,'late','off',paths)['first_t'],10)
        left['rounds'][2].update(m_ids=[401],rho=[1,2])
        with self.assertRaisesRegex(ValueError,'first_switch'):
            panel.edge(key,'late','off',paths)
