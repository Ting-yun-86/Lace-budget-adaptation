from copy import deepcopy
from unittest import TestCase

from scripts import graded_knockout as ko
from scripts.graded_knockout_panel import compare


def opportunities():
    modes=('M_pressure','M_replacement','M_overlap','E_overlap')
    return {name:{m:dict(first_t=None) for m in modes}
            for name,_,_,a in ko.base.tasks() if a in ko.ARMS}


def trace():
    return dict(initial_hv=0.,rounds=[
        dict(t=t,m_ids=[1,2],m_pass=[1,2],e_ids=[1],generation={},wait_before=0,
             balance={},m_leaf=[1],e_leaf=[1],ticks=120+t,feasible=0,raw_hv=0.,hits=0,
             archive_size=0) for t in range(1,21)])


class KnockoutTests(TestCase):
    def test_all_or_none_without_outcomes(self):
        x=opportunities()
        self.assertFalse(ko.assignment(x)[1])
        x['FX-03-GG']['M_pressure']['first_t']=7
        x['FX-01-SS']['E_overlap']['first_t']=4
        x['FX-01-SS']['M_overlap']['first_t']=4
        groups,jobs=ko.assignment(x)
        self.assertEqual(len(jobs),32)
        self.assertEqual({(j['arm'],j['variant']) for j in jobs},{('SS','D0'),('GG','P0')})
        self.assertEqual(sum(t['first_t'] is None for t in jobs),30)
        self.assertEqual(jobs[0]['first_stage'],'M')
        self.assertEqual(sum(g['changed_paths'] for g in groups),2)
        del x['FX-01-SS']
        with self.assertRaisesRegex(ValueError,'original_grid'):
            ko.assignment(x)

    def test_replay_validates_the_entire_common_prefix(self):
        left=trace()
        right=deepcopy(left)
        self.assertIsNone(compare(left,right,dict(first_t=None,first_stage=None)))
        right['rounds'][4]['e_ids']=[2]
        self.assertEqual(compare(left,right,dict(first_t=5,first_stage='E')),1)
        with self.assertRaisesRegex(ValueError,'first_divergence'):
            compare(left,right,dict(first_t=5,first_stage='M'))
        right['rounds'][1]['hits']=1
        with self.assertRaisesRegex(ValueError,'same_outcome'):
            compare(left,right,dict(first_t=5,first_stage='E'))

    def test_registration_and_unchanged_scores(self):
        cfg,jobs,original=ko.design()
        self.assertEqual(len(jobs),80)
        rows=[]
        for t in jobs:
            data=original[t['base_id']]|t|dict(replaced=1 if t['first_t'] is not None else None)
            rows.append({k:data[k] for k in ko.FIELDS})
        x=ko.analyze(rows,jobs,original,cfg['groups'])
        self.assertTrue(all(v['gain']==0. for p in x['panels'] for v in p['contrasts']))
        self.assertEqual(set(x['gain_GG_minus_SS']),{'P0','D0'})
        with self.assertRaisesRegex(ValueError,'schedule'):
            ko.analyze(rows[:-1],jobs,original,cfg['groups'])
        bad=deepcopy(rows)
        bad[0]['variant']='unregistered'
        with self.assertRaisesRegex(ValueError,'prelisted_intervention'):
            ko.analyze(bad,jobs,original,cfg['groups'])
        item=next(r for r in rows if r['first_t'] is None)
        item['strict']+=1
        with self.assertRaisesRegex(ValueError,'unchanged_actions'):
            ko.analyze(rows,jobs,original,cfg['groups'])
