import unittest
from scripts.eng_panel import matrix,expectation
from scripts.verify_engineering import validate_panel
from design.graded_sampling import initial_points
from src.m1 import fingerprint


def example():
    tasks=matrix()
    release=dict(source_sha='1'*40,tasks_sha256=fingerprint(tasks),actions_run='7',
                 roles=['engineering_only'],generation_requests=0,formal_sample=False)
    cells=[]
    for t in tasks.values():
        r=expectation(t)
        c=r['counts']
        cells.append(dict(**t,source_sha=release['source_sha'],release_sha256=fingerprint(release),
                          formal_sample=False,generation_requests=0,logical=c,fits=r['fits'],
                          ticks=c['M']+5*c['E'],initial_design=fingerprint(initial_points(t['seed'])),
                          replay_verified=True,status='completed'))
    totals={g:sum(row['logical'][g] for row in cells) for g in 'FME'}
    ticks=totals['M']+5*totals['E']
    lengths=[[1,2,3]]*4
    cert=dict(kind='engineering_certificate',status='passed',source_sha=release['source_sha'],
              release_sha256=fingerprint(release),actions_run='7',panel_sha256=fingerprint(cells),
              completed=24,unresolved=0,counts=totals,ticks=ticks,C=ticks/5,a0_prefixes=lengths,
              fits=sum(r['fits'] for r in cells),generation_requests=0,formal_sample=False,
              pilot_dispatched=False)
    return release,cert,cells,lengths


class EngineeringReadbackTest(unittest.TestCase):
    def test_panel_and_bounds(self):
        release,cert,rows,lengths=example()
        self.assertEqual(validate_panel(release,cert,rows,lengths),fingerprint(cert))
        self.assertLess(cert['C'],16800)
        self.assertEqual(cert['counts']['M'],42000)
        self.assertEqual(cert['counts']['E'],8152)
        self.assertEqual(cert['fits'],120)
        for field,bad in [('completed',23),('formal_sample',True),('unresolved',1),
                          ('release_sha256',''),('pilot_dispatched',True),('C',16800)]:
            with self.assertRaisesRegex(ValueError,'eng_certificate'):
                validate_panel(release,cert|{field:bad},rows,lengths)

    def test_self_consistent_but_invalid_panel(self):
        r,c,cells,lengths=example()
        for changes in [dict(source_sha='2'*40),dict(status='unresolved'),dict(replay_verified=False),
                        dict(initial_design='0'*64),dict(ticks=cells[0]['ticks']+1),dict(generation_requests=1),
                        dict(logical=cells[0]['budgets']),dict(task_id='ENG-02')]:
            data=[cells[0]|changes]+cells[1:]
            with self.assertRaisesRegex(ValueError,'eng_result'):
                validate_panel(r,c|dict(panel_sha256=fingerprint(data)),data,lengths)
