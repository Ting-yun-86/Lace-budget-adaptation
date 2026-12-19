"""Offline checks for the published rehearsal. No API, models or raw ledgers."""
import json
from unittest import TestCase

from design.rehearsal import ARMS
from scripts.graded_public import DEFAULT, PLAN, read_table, verify as pilot
from scripts.graded_resources import plan, scenarios
from scripts.rehearsal_diagnostics import (PUBLIC, cells_by_rule, check_switches, paired_block,
                                            switch_row, verify)
from scripts.rehearsal_figure import derive
from scripts.rehearsal_labels import count_cell, from_features, validate, committed_path


class RehearsalReleaseTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.protocol = json.loads((PLAN/'protocol.json').read_bytes())
        cls.cells = read_table(PUBLIC/'cells.csv')
        cls.proposals = read_table(PUBLIC/'proposals.csv')
        cls.switches = read_table(PUBLIC/'switches.csv')

    def test_public_chain_and_figure(self):
        self.assertTrue(pilot(DEFAULT)['verdict']['passed'])
        report = verify(PUBLIC)
        self.assertEqual(report['formal_blocks'],0)
        self.assertEqual(len(self.switches),4*sum(
            p['status']=='accepted' for p in self.proposals))
        for a in ARMS:
            d = report['by_arm'][a]
            self.assertEqual(d['comparisons'],d['higher']+d['tied']+d['lower'])
            self.assertEqual(d['switched'],d['M']+d['E'])
        rules = read_table(PUBLIC/'rules.csv')
        paths, finalists = derive(rules,self.proposals)
        for a in ARMS:
            self.assertEqual(len(paths[a]),4)
            self.assertEqual(paths[a],sorted(paths[a]))
            self.assertEqual(paths[a][-1],max(r['mean_U'] for r in rules
                                              if r['arm']==a and r['role']=='development'))
            self.assertEqual(sum(r[0]==a and r[2] for r in finalists),1)

    def test_rejects_impossible_supply_time_and_area(self):
        for change in (dict(m_pass=1481),dict(e_hit=281),dict(strict=-1),
                       dict(elapsed_s=0),dict(first_feasible_C=23.9),
                       dict(hv_at_C60=-1),dict(hv_at_C600=5)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                cells_by_rule([self.cells[0]|change])

    def test_influence_keeps_both_families_and_does_not_drop_zeros(self):
        results = verify(PUBLIC)
        rows = read_table(PUBLIC/'paired.csv')
        impacts = results['mock_influence']
        self.assertEqual(len(impacts),4)
        self.assertAlmostEqual(sum(x['mean_contribution'] for x in impacts),
                               results['mock_test_by_cost'][-1]['delta_U'],places=13)
        for r,influence in zip(rows,impacts,strict=True):
            other = sum(x['delta_U']*(.5 if x['problem']==r['problem'] else .25)
                        for x in rows if x is not r)
            self.assertAlmostEqual(influence['family_weighted_delta_without_pair'],other,places=13)

    def test_family_weighting_under_unequal_seed_and_task_counts(self):
        families = dict(a='first',b='first',c='second')
        design = [('a',1),('a',2),('a',3),('b',1),('c',1)]
        rows = [(k,s,int(k=='b'),int(k=='c')) for k,s in design]
        self.assertEqual(paired_block(families,design,rows),(.25,.5,-.25))
        self.assertEqual(paired_block(families,design,rows[::-1]),(.25,.5,-.25))
        for bad in (rows[1:],rows+[rows[1]],rows[1:]+[('a',1,None,0)],
                    rows[1:]+[('a',1,float('nan'),0)]):
            with self.assertRaises(ValueError):
                paired_block(families,design,bad)

    def test_capacity_counts_stage_barriers_and_stays_offline(self):
        panel = plan(1,4,4,4,[1,2,3,6])
        self.assertEqual((panel['max_solves'],panel['max_fits'],panel['max_C']),(88,1760,52800))
        self.assertEqual((panel['waves'],panel['median_s'],panel['p90_s']),(33,2.5,6))
        altered = plan(3,2,3,5,[10],1)
        self.assertEqual(altered['waves'],3*(16*2+4*3+2*5))
        for n in (0,True,1.5,-1):
            with self.assertRaises(ValueError):
                plan(n,1,1,1,[1])
        grid = scenarios()
        self.assertFalse(grid['dispatch_enabled'])
        self.assertEqual([row['blocks'] for row in grid['sensitivity']],[8,13,32,71])
        self.assertEqual(scenarios(blocks=1)['sensitivity'][0]['illustrative_reserve_usd_micros'],
                         96000)

    def test_rejects_missing_or_impossible_purchase_comparison(self):
        rows = self.switches
        i = next(i for i,r in enumerate(rows) if r['stage'])
        for bad in (rows[1:], rows+[rows[0]], rows[:i]+[rows[i]|dict(replaced=0)]+rows[i+1:],
                    rows[:i]+[rows[i]|dict(first_t=21)]+rows[i+1:]):
            with self.assertRaises(ValueError):
                check_switches(self.cells,self.proposals,bad,self.protocol)

    def test_aggregation_excludes_coordinates_and_ordinal_lists(self):
        task = dict(problem='synthetic',seed=2,extra='private')
        probe = dict(stage='E',t=2,child_ids=[22,23],parent_ids=[23,24],pool=[22,23,24,25])
        row = switch_row('gpt',1,task,probe)
        self.assertEqual(row,dict(arm='gpt',slot=1,problem='synthetic',seed=2,
                                  stage='E',first_t=2,pool=4,bought=2,replaced=1))
        self.assertIsNone(switch_row('gpt',1,task,None)['replaced'])
        for change in (dict(pool=[22,23]),dict(parent_ids=[23,23]),
                       dict(child_ids=[22]),dict(child_ids=[24,23])):
            with self.assertRaises(ValueError):
                switch_row('gpt',1,task,probe|change)

    def test_path_match_uses_actual_purchases_and_batch_order(self):
        def stamp(groups):
            seq = []
            rows = [dict(group=g,results=[dict(point=[x]) for x in xs]) for g,xs in groups]
            self.assertEqual(list(committed_path(rows,seq)),rows)
            return seq
        original = stamp([('F',[.1,.2]),('M',[.1])])
        self.assertEqual(stamp([('F',[.1,.2]),('M',[.1])]),original)
        for groups in ([('F',[.2,.1]),('M',[.1])],[('F',[.1,.2]),('M',[.2])],
                       [('F',[.1]),('F',[.2]),('M',[.1])],[('F',[.1,.2]),('E',[.1])]):
            self.assertNotEqual(stamp(groups),original)

    def test_label_audit_tracks_mismatches_without_querying_unbought_values(self):
        def batch(g,values):
            return dict(group=g,results=[dict(point=[.25,0.],value=values)])
        f = batch('F',[.75,1.])
        m = batch('M',[0.])
        counts = count_cell('LIRCMOP1',[f,m])
        self.assertEqual(counts['M']['equal_zero'],1)
        self.assertEqual(counts['M']['sign_matches'],1)
        self.assertEqual(counts['E']['bought'],0)
        counts = count_cell('LIRCMOP1',[f,m,batch('E',[-.2])])
        self.assertEqual(counts['E']['sign_matches'],0)
        self.assertEqual(from_features('MW7','M',.1,(1.,0.)),
                         from_features('MW7','M',.9,(1.,0.)))
        for seq in ([m],[f,m,m],[f,batch('E',[0.])],[f,f]):
            with self.assertRaises(ValueError):
                count_cell('MW7',seq)
        rows = read_table(PUBLIC/'labels.csv')
        validate(rows,self.cells)
        for bad in (rows[1:],rows+[rows[0]],[rows[0]|dict(sign_matches=-1)]+rows[1:]):
            with self.assertRaises(ValueError):
                validate(bad,self.cells)
