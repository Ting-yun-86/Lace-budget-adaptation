"""Independent public-table checks. No need for a local solver or private data."""
import csv
from decimal import Decimal
from itertools import product
import json
from statistics import mean
from unittest import TestCase

from scripts import graded_timing as gt


def rows(folder, name):
    with (folder/(name+'.csv')).open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


class GGTimingResultsTests(TestCase):
    def test_new_charges_and_control_identity(self):
        result = gt.verify()
        cells = rows(gt.PUBLIC,'cells')
        old = {r['task_id']:r for r in rows(gt.ec.PUBLIC,'cells') if r['arm']=='GG'}
        reused = [r for r in cells if r['reused']=='True']
        new = [r for r in cells if r['reused']=='False']
        self.assertEqual((len(new),len(reused)),(144,48))
        self.assertEqual({r['task_id'] for r in reused},set(old))
        self.assertEqual(len({r['task_id'] for r in cells}),192)
        self.assertEqual(result['new_measurements'],3*len(new))
        self.assertEqual(sum(Decimal(r['C']) for r in new),Decimal(str(result['C'])))
        for r in cells:
            for cost in (150,300,320):
                self.assertEqual(int(r[f'M_C{cost}'])+5*int(r[f'E_C{cost}']),5*cost)
            if r['reused']=='True':
                self.assertEqual(r['cohort'],'original')
                self.assertIn(r['mode'],('off','on'))
                for k in r.keys() & old[r['task_id']].keys():
                    self.assertEqual(r[k],old[r['task_id']][k])

    def test_two_cohorts_from_raw_csv_decimals(self):
        src = json.loads((gt.PUBLIC/'summary.json').read_bytes(),parse_float=Decimal)
        self.assertEqual(src['decision']['source_sha'],'ae668bdd5a9cd254b6893d85ac9b64c259aa117b')
        index = {(r['problem'],int(r['seed']),r['mode']):r for r in rows(gt.PUBLIC,'cells')}
        for cohort,start in (('original',4501),('replication',4601)):
            group = {}
            for p,s in product(('MW7','LIRCMOP1'),range(start,start+12)):
                a,b,c,d = [index[p,s,k] for k in ('off','early','late','on')]
                for x,y in ((a,c),(b,d)):
                    self.assertEqual(x['cohort'],cohort)
                    self.assertEqual(y['cohort'],cohort)
                    for k in x:
                        if k.endswith('_C150'):
                            self.assertEqual(x[k],y[k])

                def u(r,cost=320):
                    return Decimal(r[f'U_C{cost}'])

                def after_hit(r):
                    return u(r)-u(r,150) if int(r['feasible_C150']) else Decimal(0)

                low = u(b,150)-u(c,150)
                swing = (u(d)-u(d,150))-(u(a)-u(a,150))
                existing = after_hit(d)-after_hit(a)
                group[p,s] = dict(d150=low,d300=u(d,300)-u(a,300),d320=u(d)-u(a),
                                  swing=swing,carry=swing-(u(d)-u(b)),on_early=u(d)-u(b),
                                  early_off=u(b)-u(a),late_off=u(c)-u(a),
                                  interaction=(u(d)-u(c))-(u(b)-u(a)),
                                  existing=existing,new_success=swing-existing)
            stats = src['analysis'][cohort]
            for problem in ('MW7','LIRCMOP1','overall'):
                sub = [r for (p,_),r in group.items() if problem in (p,'overall')]
                ref = stats[problem]
                self.assertEqual(ref['n'],len(sub))
                for k in sub[0]:
                    self.assertAlmostEqual(mean(r[k] for r in sub),ref['means'][k],places=14)
                self.assertEqual(sum(r['d150']>0>r['d320'] for r in sub),ref['higher_to_lower'])
            omitted = [[v for (_,i),v in group.items() if i!=s] for s in range(start,start+12)]
            flips = sum(mean(v['d150'] for v in subset)>0>mean(v['d320'] for v in subset)
                        for subset in omitted)
            self.assertEqual(flips,stats['positive_to_negative'])
