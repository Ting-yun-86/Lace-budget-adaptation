"""Rebuild the exploratory pilot figure from the public tables. matplotlib only.

Question: did the fixed baseline supply real choices at E and any gain over
initialization? Read the eight task/seed pairs in the same order in each panel.
Only G00 has shadow decisions. Paired contrasts use all 32 terminal values.
"""
import argparse
import csv
from itertools import product
import json
from pathlib import Path

from scripts.graded_public import verify

ROOT = Path(__file__).resolve().parents[1]
KEYS = tuple(product(('MW7','LIRCMOP1'),range(3101,3105)))
GROUPS = ('G00','G10','G01','G11')


def check(ok, message):
    if not ok:
        raise ValueError(message)


def inspect(folder):
    def index(file, by, expected):
        with (folder/(file+'.csv')).open(encoding='utf-8-sig',newline='') as f:
            records = list(csv.DictReader(f))
        items = {by(row):row for row in records}
        check(len(records)==len(items) and set(items)==set(expected), 'incomplete_'+file)
        return items

    def key(r):
        return (r['problem'],int(r['seed']))

    cells = index('cells', lambda r:(key(r), r['group']), product(KEYS,GROUPS))
    pairs = index('paired', key, KEYS)
    rounds = index('rounds', lambda r:(key(r),r['group'],int(r['t'])),
                   product(KEYS,GROUPS,range(1,21)))
    summary = json.loads((folder/'summary.json').read_bytes())['decision']
    check(summary['completed']==32 and summary['unresolved']==0 and not summary['formal_sample'],
          'unverified_panel')
    data = []
    for k in KEYS:
        base = cells[k,'G00']
        initial = float(base['initial_hv'])
        delta = []
        for g, label in zip(GROUPS, ('','M','E','joint'), strict=True):
            c = cells[k,g]
            check(c['verified']=='True' and c['status']=='completed'
                  and float(c['initial_hv'])==initial, 'unpaired_start')
            hv = initial
            passed = spent = 0
            states = []
            for t in range(1,21):
                r = rounds[k,g,t]
                passed += int(r['new_m_pass'])
                spent += int(r['e_buy'])
                strict = int(r['strict'])
                check(spent==min(passed,14*t) and passed==int(r['cumulative_m_pass'])
                      and strict==int(passed>14*t) and hv<=float(r['raw_hv'])<=4,
                      'invalid_round')
                hv = float(r['raw_hv'])
                if g=='G00':
                    swapped = int(r['shadow_count'] or 0)
                    check((r['shadow_count']=='')==(int(r['e_buy'])==0)
                          and 0<=swapped<=strict*int(r['e_buy']), 'invalid_shadow')
                    states.append(3 if swapped else 2 if strict else int(int(r['e_buy'])>0))
            check(hv==float(c['raw_hv']) and passed==int(c['m_pass']) and
                  spent+20==int(c['E']), 'invalid_totals')
            if g=='G00':
                check(states.count(3)==int(c['shadow_rounds']) and
                      sum(v>1 for v in states)==int(c['strict_rounds']), 'shadow_totals')
                profile = dict(passed=passed, spent=spent, states=states, gain=hv-initial)
            else:
                diff = hv-float(base['raw_hv'])
                check(abs(diff-float(pairs[k]['raw_hv_'+label]))<=1e-12, 'invalid_difference')
                delta.append(diff)
        data.append(dict(key=k, delta=delta, **profile))
    return data


def draw(data, output, audit=False):
    import matplotlib as mpl
    mpl.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch, Rectangle
    from matplotlib.ticker import MaxNLocator

    ink, grey, light = '#203347','#657581','#d8e0e6'
    blue, orange, teal = '#356c9d','#b45721','#107670'
    mpl.rcParams.update({'font.family':'sans-serif','font.sans-serif':['Arial','DejaVu Sans'],
        'font.size':7, 'text.color':ink, 'axes.labelcolor':ink, 'ytick.color':ink,
        'xtick.color':ink, 'axes.edgecolor':grey, 'axes.spines.right':False,
        'axes.spines.top':False, 'axes.spines.left':False, 'axes.linewidth':.55,
        'ytick.major.size':0, 'xtick.major.size':2, 'xtick.major.width':.55,
        'xtick.labelsize':6.5, 'ytick.labelsize':6.5, 'legend.frameon':False,
        'svg.fonttype':'none','svg.hashsalt':'graded-pilot-1.1','pdf.fonttype':42})
    fig, grid = plt.subplots(2,2, figsize=(180/25.4,113/25.4))
    fig.subplots_adjust(left=.163,right=.974,bottom=.105,top=.869,wspace=.155,hspace=.61)
    a,b,c,d = grid.flat
    titles = ['First-stage supply', 'Second-stage decisions', 'Baseline search gain',
              'Paired changes in final hypervolume']
    ys = range(8)
    for idx,(ax,title) in enumerate(zip(grid.flat,titles,strict=True)):
        ax.text(-.07,1.235,'abcd'[idx],weight='bold',fontsize=9,transform=ax.transAxes)
        ax.text(0,1.235,title,weight='bold',fontsize=7.5,transform=ax.transAxes)
        ax.set_ylim(7.55,-.55)
        ax.set_yticks(ys, labels=[f'{p}   {s}' for p,s in KEYS] if idx%2==0 else [])
        ax.axhline(3.5,color=grey,lw=.55,zorder=0)
        if ax is not b:
            ax.set_axisbelow(True)
            ax.grid(axis='x', color=light,lw=.35)

    def legend(ax, handles):
        ax.legend(handles=handles, loc='lower left',bbox_to_anchor=(0,1.027),ncol=len(handles),
                  fontsize=6.2,handlelength=1.1,handletextpad=.45,borderaxespad=0,
                  columnspacing=1.05,borderpad=0)

    spent = [r['spent'] for r in data]
    waiting = [r['passed']-r['spent'] for r in data]
    a.barh(ys, spent, height=.59, color=blue)
    a.barh(ys, waiting, left=spent, height=.59, color='#bdcfe0')
    a.axvline(280,ls=(0,(2.0,1.6)),color=orange,lw=.8)
    limit = max(310,max(r['passed'] for r in data)*1.06)
    a.set_xlim(0,limit)
    a.xaxis.set_major_locator(MaxNLocator(5,integer=True))
    a.set_xlabel('M passes after initialization (G00)')
    legend(a,[Patch(color=blue,label='Bought E'),Patch(color='#bdcfe0',label='Waiting'),
              Line2D([],[],ls='--',color=orange,lw=.8,label='E limit (280)')])

    colors = ['#edf0f2','#a5b3bd','#e5a560',teal]
    for y,r in enumerate(data):
        for t,state in enumerate(r['states'],1):
            b.add_patch(Rectangle((t-.47,y-.418),.94,.836,facecolor=colors[state],lw=0))
            if state==3:
                b.plot(t,y,'o',ms=1.9,mew=0,color='white')
            elif state==2:
                b.plot(t,y,'_',ms=3,mew=.7,color=ink)
    b.set_xticks([1,5,10,15,20])
    b.set_xlim(.5,20.5)
    b.set_xlabel('Decision round (G00)')
    legend(b,[Patch(facecolor=v,label=l) for v,l in zip(colors,('Empty','All','Same','Switched'))])

    c.barh(ys,[r['gain'] for r in data],height=.57,color=teal)
    for ax,field in ((a,'passed'),(c,'gain')):
        for y,row in enumerate(data):
            if row[field]==0:
                ax.text(.024,y,'0',transform=ax.get_yaxis_transform(),va='center',
                        fontsize=6.4,color=grey)
    c.set_xlim(0,max(1,max(r['gain'] for r in data)*1.06))
    c.xaxis.set_major_locator(MaxNLocator(5))
    c.set_xlabel('Final minus initial feasible HV (G00)')
    c.text(0,1.05,'True joint passes only   /   reference point (2, 2)',
           transform=c.transAxes,fontsize=6.4,color=grey)
    shapes = [('o',blue,'M only'),('^',orange,'E only'),('s',ink,'Both')]
    d.axvline(0,color=grey,lw=.6)
    handles = []
    for j,(marker,color,name) in enumerate(shapes):
        for y,row in enumerate(data):
            d.plot(row['delta'][j],y+(j-1)*.25,marker=marker,ms=2.9,mew=.25,
                   mec='white',color=color,ls='none')
        handles.append(Line2D([],[],color=color,marker=marker,ms=3,ls='none',label=name))
    spread = max(abs(v) for r in data for v in r['delta']) or .01
    d.set_xlim(-1.1*spread,1.1*spread)
    d.xaxis.set_major_locator(MaxNLocator(5,symmetric=True))
    d.set_xlabel('Adaptive arm minus G00 (HV)')
    legend(d,handles)
    fig.canvas.draw()
    for x,y in ((a,b),(c,d),(a,c),(b,d)):
        q,r = x.get_position(),y.get_position()
        check(max(abs(q.width-r.width),abs(q.height-r.height))<1e-8,'panel_size')
    output.mkdir(parents=True,exist_ok=True)
    stem = output/'pilot'
    if audit:
        from audit_panel_alignment import require_matplotlib_panel_alignment
        require_matplotlib_panel_alignment(fig,json_out=str(stem)+'.alignment.json',
            overlay_svg=str(stem)+'.alignment.svg',tolerance_pt=1.5,gutter_tolerance_pt=1.5,
            strict=True)
    svg = stem.with_suffix('.svg')
    fig.savefig(svg,metadata={'Date':None})
    # Keep line breaks in path data as separators and drop redundant spaces.
    svg.write_bytes(b'\n'.join(s.rstrip() for s in svg.read_bytes().split(b'\n')))
    fig.savefig(stem.with_suffix('.pdf'),metadata={'CreationDate':None})
    fig.savefig(stem.with_suffix('.png'),dpi=320)
    plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data',type=Path,default=ROOT/'registry/graded/pilot-v1.1')
    p.add_argument('--out',type=Path,default=ROOT/'artifacts/graded/figures/pilot-v1.1')
    p.add_argument('--audit',action='store_true')
    args = p.parse_args()
    verify(args.data)
    draw(inspect(args.data),args.out,args.audit)


if __name__=='__main__':
    main()
