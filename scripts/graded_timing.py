"""Offline reconstruction of GG timing contrasts from de-identified purchases."""
import argparse
import json
from pathlib import Path
from statistics import fmean

from design.graded_equal_cost import SIZES, TARGETS
from design.graded_pressure_timing import MODES, SWITCH
from scripts import graded_equal_cost as ec
from scripts.graded_public import ROOT, need, read_table
from src.m1 import fingerprint


CFG = ROOT/'configs/graded/gg-timing-v1.json'
PUBLIC = ROOT/'registry/graded/gg-timing-v1'
COHORTS = {'original': ec.SEEDS, 'replication': tuple(range(4601, 4613))}
CONTRASTS = [('on','off'), ('early','off'), ('on','early'), ('late','off'), ('on','late')]
KEY = ('task_id','cohort','problem','seed','mode','reused')
BASE = ('F','M','E','C','fits','initial_feasible','initial_hv','feasible','first_feasible_C',
        'U','max_hv_error','m_pass','strict','hits','early_rounds','eligible_late','active_late')
POINT = ('F','M','E','feasible','U','pass')
FIELDS = KEY + BASE + tuple(f'{k}_C{c}' for c in TARGETS for k in POINT)
EDGE = ('cohort','problem','seed','left','right','first_t','before_ticks','replaced')


def config():
    ec.verify()
    c = json.loads(CFG.read_bytes())
    src = json.loads((ec.PUBLIC/'summary.json').read_bytes())['decision']
    old = json.loads((ec.fx.PLAN/'protocol.json').read_bytes())
    used = set(old['PIL']['seeds']) | set(ec.fx.SEEDS) | set(ec.SEEDS)
    for k in ('dev_seeds','mock_validation_seeds','mock_test_seeds'):
        used.update(old['rehearsal'][k])
    need(fingerprint(c) == 'b87800856c18b72cff6064bc94890d3ec789e6102f9528ab45ef640e209f368d'
         and src['analysis_sha256'] == c['source_ec_analysis'] and c['problems'] == list(ec.PROBLEMS)
         and all(list(v) == c[k] for k, v in COHORTS.items())
         and used.isdisjoint(COHORTS['replication']) and SWITCH == 750
         and c['targets'] == list(TARGETS) and c['modes'] == {k:list(v) for k,v in MODES.items()}
         and c['effects'] == [x+'-'+y for x,y in CONTRASTS] + ['interaction'], 'timing_design')
    return c


def grid():
    return [(g,p,s) for g,seeds in COHORTS.items() for s in seeds for p in ec.PROBLEMS]


def jobs():
    old = {(p,s,on):name for name,p,s,a,on in ec.tasks() if a == 'GG'}
    for i,(g,p,s) in enumerate(grid(),1):
        for mode in MODES:
            reuse = g == 'original' and mode in ('off','on')
            name = old[p,s,mode == 'on'] if reuse else f'GT-{i:02d}-{mode}'
            yield name,g,p,s,mode,reuse


def validate_cell(r):
    need(all(type(r[k]) is int for k in ('F','M','E','fits','initial_feasible','feasible',
         'm_pass','strict','hits','early_rounds','eligible_late','active_late'))
         and (r['F'],r['M'],r['fits']) == (3600,1500,20) and 0 <= r['m_pass'] <= 1480 and
         r['E'] == 20+min(280,r['m_pass']) and r['C'] == 300+r['E'] and
         0 <= r['strict'] <= 20 and 0 <= r['hits'] <= r['E']-20 and
         r['feasible'] == r['initial_feasible']+r['hits'] and 0 <= r['initial_feasible'] <= 20 and
         0 <= r['initial_hv'] <= 4 and (r['initial_feasible'] or not r['initial_hv']) and
         0 <= r['max_hv_error'] <= 1e-12 and 0 <= r['U'] <= 1, 'terminal')
    first = r['first_feasible_C']
    need((first is None and not r['feasible'] and not r['U']) or
         (r['feasible'] and first is not None and 24 <= first <= r['C'] and
          (first == 24) == bool(r['initial_feasible'])), 'first_feasible')
    prev = (20,20,20,r['initial_feasible'],r['initial_hv']/4,0)
    for c in TARGETS:
        point = tuple(r[f'{k}_C{c}'] for k in POINT)
        f,m,e,n,u,b = point
        t, rem = divmod(f-20,179)
        end = 20+sum(SIZES[:t])
        need(all(type(x) is int for x in (f,m,e,n,b)) and rem == 0 and 1 <= t <= 20 and
             20+sum(SIZES[:t-1]) < m <= end and e <= 20+14*(t-(m<end)) and
             m+5*e == 5*c and e-20 <= b <= m-20 and 0 <= b-prev[5] <= m-prev[1] and
             all(prev[i] <= point[i] <= r[k] for i,k in
                 [(0,'F'),(1,'M'),(2,'E'),(3,'feasible'),(5,'m_pass')]) and
             prev[4]-1e-12 <= u <= r['U']+1e-12 and 0 <= u <= 1 and
             bool(n) == (first is not None and first <= c) and (n or not u) and
             n-prev[3] <= e-prev[2] and (n != prev[3] or u == prev[4]) and
             r['feasible']-n <= r['E']-e and (n != r['feasible'] or u == r['U']), 'paid')
        if c == 150:
            need(r['early_rounds'] == t, 'early_rounds')
        if c == 320:
            need(0 <= r['eligible_late'] <= t-r['early_rounds'] and
                 r['active_late'] == r['eligible_late'] * MODES[r['mode']][1], 'late_rounds')
        prev = point


def validate(cells, edges):
    planned = list(jobs())
    need(len(cells) == len(planned) == 192 and len(edges) == 240, 'size')
    old = {r['task_id']:r for r in read_table(ec.PUBLIC/'cells.csv') if r['arm']=='GG'}
    idx, initial = {}, {}
    for r, job in zip(cells, planned, strict=True):
        name,g,p,s,mode,reused = job
        need(tuple(r) == FIELDS and tuple(r[k] for k in KEY) == job and
             type(r['reused']) is bool, 'row_order')
        validate_cell(r)
        if reused:
            x = old[name]
            need(all(r[k] == x[k] for k in r.keys() & x.keys()) and r['hits'] == x['e_hit'],
                 'historical_control')
        start = (r['initial_feasible'],r['initial_hv'])
        need(initial.setdefault((g,p,s),start) == start, 'pairing')
        idx[g,p,s,mode] = r
    keys = [(g,p,s,a,b) for g,p,s in grid() for a,b in CONTRASTS]
    for edge,key in zip(edges,keys,strict=True):
        need(tuple(edge) == EDGE and tuple(edge[k] for k in EDGE[:5]) == key, 'edge_order')
        g,p,s,a,b = key
        x,y = idx[g,p,s,a],idx[g,p,s,b]
        t,tick,n = (edge[k] for k in EDGE[5:])
        late = MODES[a][0] == MODES[b][0]
        if t is None:
            need(tick is n is None and all(x[k] == y[k] for k in FIELDS[len(KEY):]
                 if k not in ('active_late','max_hv_error')), 'same_path')
        else:
            need(type(t) is type(tick) is type(n) is int and 1 <= t <= 20 and
                 1 <= n <= SIZES[t-1] and 120+sum(SIZES[:t-1]) <= tick <=
                 120+sum(SIZES[:t-1])+70*(t-1) and tick%5 == 0 and
                 ((a,b) == ('on','off') or (tick >= SWITCH) == late), 'edge_phase')
        for c in TARGETS:
            if t is None or tick >= c*5:
                need(all(x[f'{k}_C{c}'] == y[f'{k}_C{c}'] for k in POINT), 'prefix')
    return idx


def changes(group):
    """All gains use the full denominator, including empty archives."""
    def u(mode,c):
        return group[mode][f'U_C{c}']
    def gain(mode):
        return u(mode,320)-u(mode,150)
    def first_gain(mode):
        return gain(mode) if not group[mode]['feasible_C150'] else 0.
    out = {f'd{c}': u('on',c)-u('off',c) for c in TARGETS}
    for left,right in CONTRASTS:
        out[left+'_'+right] = u(left,320)-u(right,320)
    out['swing'] = out['d320']-out['d150']
    out['carry'] = out['early_off']-out['d150']
    out['interaction'] = out['on_early']-out['late_off']
    out['new_success'] = first_gain('on')-first_gain('off')
    out['existing'] = (gain('on')-first_gain('on'))-(gain('off')-first_gain('off'))
    need(abs(out['swing']-out['carry']-out['on_early']) <= 1e-12 and
         abs(out['swing']-out['new_success']-out['existing']) <= 1e-12 and
         abs(out['interaction']-out['on_late']+out['early_off']) <= 1e-12, 'partition')
    return out


def summarize(rows, cells, edges):
    names = list(rows[0])[3:]
    n = len(rows)
    means = {k:fmean(r[k] for r in rows) for k in names}
    modes = {}
    for mode in MODES:
        subset = [r for r in cells if r['mode']==mode]
        need(len(subset)==n, 'denominator')
        modes[mode] = {str(c):dict(U=fmean(r[f'U_C{c}'] for r in subset),
                       success=sum(r[f'feasible_C{c}']>0 for r in subset),
                       **{k:sum(r[f'{k}_C{c}'] for r in subset) for k in ('F','M','E','pass','feasible')})
                       for c in TARGETS}
    activity = {}
    for left,right in [('on','early'),('late','off')]:
        ee = [e for e in edges if e['left']==left and e['right']==right]
        need(len(ee)==n, 'edges')
        activity[left] = dict(opportunity=sum(bool(r['active_late']) for r in cells if r['mode']==left),
                              changed_before_320=sum(e['first_t'] is not None and
                                                     e['before_ticks']<1600 for e in ee))
    return dict(n=n, means=means, modes=modes, activity=activity,
                higher_to_lower=sum(r['d150']>0>r['d320'] for r in rows),
                lower_to_higher=sum(r['d150']<0<r['d320'] for r in rows),
                signs={k:[sum(r[k]>0 for r in rows),sum(r[k]==0 for r in rows),
                          sum(r[k]<0 for r in rows)] for k in ('d150','d320','early_off','on_early','late_off')})


def analyze(cells, edges):
    idx = validate(cells, edges)
    paired = [dict(cohort=g,problem=p,seed=s,**changes({m:idx[g,p,s,m] for m in MODES}))
              for g,p,s in grid()]
    stats = {}
    for g,seeds in COHORTS.items():
        stats[g] = {}
        for p in (*ec.PROBLEMS, 'overall'):
            def sub(data):
                return [r for r in data if r['cohort']==g and p in ('overall',r['problem'])]
            r = sub(paired)
            need(len(r)==(24 if p=='overall' else 12), 'balanced')
            stats[g][p] = summarize(r,sub(cells),sub(edges))
        both = [z for z in paired if z['cohort']==g]
        loo = [{k:fmean(z[k] for z in both if z['seed']!=s)
                for k in ('d150','d320','swing','carry','on_early','early_off','late_off')}
               for s in seeds]
        stats[g]['leave_seed_out'] = {k:[min(x[k] for x in loo),max(x[k] for x in loo)]
                                      for k in loo[0]}
        stats[g]['positive_to_negative'] = sum(x['d150']>0>x['d320'] for x in loo)
    return paired,stats


def totals(cells):
    new = [r for r in cells if not r['reused']]
    need(len(new)==144, 'new_count')
    return {k:sum(r[k] for r in new) for k in ('F','M','E','C','fits')}


def verify(folder=PUBLIC):
    cfg = config()
    data = {k:read_table(folder/(k+'.csv')) for k in ('cells','edges','paired')}
    paired,stats = analyze(data['cells'],data['edges'])
    summary = json.loads((folder/'summary.json').read_bytes())
    d = summary['decision']
    need(data['paired']==paired and fingerprint(paired)==fingerprint(data['paired']) and
         fingerprint(stats)==fingerprint(summary['analysis'])==d['analysis_sha256'] and
         summary['tables']=={k:fingerprint(v) for k,v in data.items()} and
         summary['config_sha256']==fingerprint(cfg) and d['id']==cfg['id'] and
         d['source_ec_analysis']==cfg['source_ec_analysis'] and d['role']=='development' and
         d['completed']==144 and d['reused']==48 and d['new_measurements']==432 and
         d['formal_sample'] is d['formal_test_released'] is False and
         d['formal_blocks']==d['generation_requests']==d['unresolved']==0 and
         all(d[k]==v<=cfg['max_'+k] for k,v in totals(data['cells']).items()) and
         all(len(d[k])==n and set(d[k])<=set('0123456789abcdef') for k,n in
             [('source_sha',40),('release_sha256',64),('receipts_sha256',64)]), 'decision')
    return dict(verified=True,completed=144,reused=48,new_measurements=432,C=d['C'],
                effects={g:a['overall']['means'] for g,a in stats.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--design',action='store_true')
    parser.add_argument('--data',type=Path,default=PUBLIC)
    args = parser.parse_args()
    print(json.dumps(config() if args.design else verify(args.data),allow_nan=False))
