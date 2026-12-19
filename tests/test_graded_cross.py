"""Synthetic design checks. No private outcomes needed during CI."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from design.proposal_space import SEEDS
from scripts import graded_cross as fx
from scripts.graded_cross_panel import cross, first_change, pending_jobs, schedule


def fixture():
    rows=[]
    for name,p,s,a in fx.tasks():
        row=dict(task_id=name,problem=p,seed=s,arm=a,F=3600,M=1500,E=20,C=320.,fits=20,
                 m_pass=0,strict=0,e_hit=0,initial_hv=0.,feasible=0,first_feasible_C=None,
                 raw_hv=0.,U=0.,training_s=1.)
        row.update({'hv_at_C%d'%c:0. for c in fx.COSTS})
        rows.append(row|dict(elapsed_s=10.,max_hv_error=0.))
    edges=[dict(problem=p,seed=s,left=a,right=b,stage=g,first_t=None,replaced=None)
           for p,s in fx.grid() for a,b,g in fx.EDGES]
    return rows,edges


class CrossTests(TestCase):
    def test_immutable_design_scope_and_crossed_sources(self):
        cfg=fx.config()
        self.assertEqual(cfg['generation_requests'],0)
        self.assertFalse(cfg['formal_sample'] or cfg['formal_test_released'])
        rules=cross(*SEEDS)
        self.assertEqual(rules['GS'],dict(M=SEEDS[1]['M'],E=SEEDS[0]['E']))
        self.assertEqual(rules['SG'],dict(M=SEEDS[0]['M'],E=SEEDS[1]['E']))
        with self.assertRaisesRegex(ValueError,'distinct_components'):
            cross(SEEDS[0],SEEDS[0])
        entries=schedule(rules)
        self.assertEqual(len({t['task_id'] for t,_ in entries}),64)
        for i in range(0,64,4):
            block=entries[i:i+4]
            self.assertEqual(len({(t['problem'],t['seed']) for t,_ in block}),1)
            self.assertEqual(len({t['rule'] for t,_ in block}),4)
            for t,p in block:
                self.assertTrue(p.pressure and t['role']==p.role=='development')
                self.assertIsNone(p.parent)

    def test_average_decomposition_with_nonzero_interaction(self):
        d=fx.effects(dict(SS=.1,GS=.4,SG=.2,GG=.7))
        self.assertAlmostEqual(d['delta'],.6)
        self.assertAlmostEqual(d['M'],.4)
        self.assertAlmostEqual(d['E'],.2)
        self.assertAlmostEqual(d['interaction'],.2)
        for invalid in (-.01,1.01,None,True,float('nan')):
            with self.assertRaises(ValueError):
                fx.effects(dict(SS=.1,GS=.4,SG=.2,GG=invalid))
        p,q=fx.PROBLEMS
        self.assertAlmostEqual(fx.equal_means([(p,1),(p,0),(q,0)]),.25)
        with self.assertRaises(ValueError):
            fx.equal_means([(p,1)])

    def test_keep_zeros_and_fail_closed_on_missing_pairs_and_overruns(self):
        rows,edges=fixture()
        paired,report=fx.analysis(rows,edges)
        self.assertEqual(len(paired),80)
        self.assertEqual(report['contrasts'][-1]['tied'],16)
        self.assertTrue(all(x['empty']==16 and x['median_first_if_feasible'] is None
                            for x in report['totals'].values()))
        for bad in [rows[:-1],rows[1:]+[rows[1]],[rows[0]|dict(E=301)]+rows[1:],
                    [rows[0]|dict(extra='sensitive')]+rows[1:]]:
            with self.assertRaises(ValueError):
                fx.analysis(bad,edges)
        for bad in [edges[:-1],edges[1:]+[edges[0]],[edges[0]|dict(first_t=21,replaced=1)]+edges[1:]]:
            with self.assertRaises(ValueError):
                fx.analysis(rows,bad)

    def test_only_the_changed_component_can_diverge_first(self):
        base=[((1,2),(1,))]*20
        altered=[base[0],((1,2),(2,))]+base[2:]
        self.assertEqual(first_change(base,altered,'E'),(2,1))
        self.assertEqual(first_change(base,base,'E'),(None,None))
        with self.assertRaisesRegex(ValueError,'different_prefix'):
            first_change(base,altered,'M')
        with self.assertRaisesRegex(ValueError,'different_prefix'):
            first_change(base,[((1,2),())]+base[1:],'E')

    def test_only_never_started_directories_can_be_scheduled(self):
        entries=[(dict(task_id='A'),None),(dict(task_id='B'),None)]
        with TemporaryDirectory() as tmp:
            home=Path(tmp)
            self.assertEqual(pending_jobs(entries,home),entries)
            (home/'A').mkdir()
            with self.assertRaisesRegex(ValueError,'unresolved_A'):
                pending_jobs(entries,home)
            (home/'A/seal.json').write_text('{}')
            self.assertEqual(pending_jobs(entries,home),entries[1:])
            (home/'A/unresolved.json').write_text('{}')
            with self.assertRaisesRegex(ValueError,'unresolved_A'):
                pending_jobs(entries,home)

    def test_public_release_when_available(self):
        if fx.PUBLIC.exists():
            self.assertEqual(fx.verify()['completed'],64)
