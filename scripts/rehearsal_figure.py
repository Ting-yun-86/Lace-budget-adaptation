"""Render the six proposal slots per arm and trace selection to paired delivery.

The unit of design replication is the entire block. Individual runs and
proposal slots are shown as observations and never used to form a CI.
"""
import argparse
from pathlib import Path

from design.graded_bridge import rule_id
from design.proposal_space import SEEDS
from design.rehearsal import ARMS
from scripts.graded_public import read_table
from scripts.rehearsal_public import verify

ROOT = Path(__file__).resolve().parents[1]
NAMES = {'gpt':'GPT', 'mutation':'Mutation'}


def derive(rows, edits):
    """Recover the common baseline, current best and validation finalists."""
    trajectories, finalists = {}, []
    common = None
    for arm in ARMS:
        def subset(role):
            return {r['rule_sha256']:r for r in rows if r['arm']==arm and r['role']==role}
        dev, val, test = (subset(r) for r in ('development','mock_validation','mock_test'))
        labels = {rule_id(r):'Start '+str(i+1) for i,r in enumerate(SEEDS)}
        if len(labels)!=2 or len(val)!=2 or len(test)!=1:
            raise ValueError('panel_extent')
        baseline = {h:dev[h]['mean_U'] for h in labels}
        if common is not None and common!=baseline:
            raise ValueError('paired_start')
        common = baseline
        best = [max(baseline.values())]
        for generation in range(1,4):
            slots = [x for x in edits if x['arm']==arm and x['generation']==generation]
            if len(slots)!=2:
                raise ValueError('slots')
            for slot in slots:
                if slot['status']=='accepted':
                    labels[slot['child_sha256']] = 'Slot '+str(slot['slot'])
            best.append(max(dev[h]['mean_U'] for h in labels))
        def dev_rank(h):
            return -dev[h]['mean_U'],dev[h]['branches'],h
        for h in sorted(val,key=dev_rank):
            finalists.append((arm, labels[h], h in test, val[h]['mean_U']))
        trajectories[arm] = best
    return trajectories, finalists


def render(folder, out, audit):
    import matplotlib as mpl
    mpl.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch, Rectangle
    from matplotlib.ticker import MaxNLocator, ScalarFormatter

    report = verify(folder)
    edits, scores, pairs = (read_table(folder/(s+'.csv')) for s in ('proposals','rules','paired'))
    curves, finalists = derive(scores, edits)
    ink, grey, light = '#203347','#677b89','#d5e1e6'
    colors = dict(gpt='#107670', mutation='#385d99')
    pale = dict(gpt='#bde4dc', mutation='#c7d9ef')
    mpl.rcParams.update({'font.family':'sans-serif','font.sans-serif':['Arial','DejaVu Sans'],
        'font.size':7, 'text.color':ink, 'axes.labelcolor':ink, 'ytick.color':ink,
        'xtick.color':ink, 'axes.edgecolor':grey, 'axes.spines.right':False,
        'axes.spines.top':False, 'axes.spines.left':False, 'axes.linewidth':.55,
        'ytick.major.size':0, 'xtick.major.size':2, 'xtick.major.width':.55,
        'xtick.labelsize':6.5, 'ytick.labelsize':6.5, 'legend.frameon':False,
        'svg.fonttype':'none', 'svg.hashsalt':'graded-rehearsal-1.1', 'pdf.fonttype':42})
    fig,grid = plt.subplots(2,2,figsize=(180/25.4,109/25.4))
    fig.subplots_adjust(left=.135,right=.962,bottom=.115,top=.859,wspace=.46,hspace=.77)
    a,b,c,d = grid.flat
    titles = ('New rules and development gains', 'Best development utility',
              'Selection on mock validation', 'Paired differences on mock test')
    for i, (ax,title) in enumerate(zip(grid.flat,titles,strict=True)):
        ax.text(-.075,1.27,'abcd'[i],weight='bold',fontsize=9,transform=ax.transAxes)
        ax.text(0,1.27,title,weight='bold',fontsize=7.6,transform=ax.transAxes)
        ax.set_axisbelow(True)
    def key(ax, handles):
        ax.legend(handles=handles, loc='lower left',bbox_to_anchor=(0,1.022),
                  ncol=len(handles),fontsize=6.4, handlelength=1.2, handletextpad=.5,
                  borderaxespad=0, columnspacing=1.3,borderpad=0)
    a.set_xlim(.5,6.5)
    a.set_ylim(1.57,-.57)
    a.set_yticks([0,1], labels=[NAMES[g] for g in ARMS])
    a.set_xticks(range(1,7))
    a.set_xlabel('Proposal slot')
    for q in edits:
        y, x = ARMS.index(q['arm']),q['slot']
        col = '#dedfe3'
        if q['status']=='accepted':
            col = '#b0e0d5' if q['changed'] else '#e8f2fa'
            value = q['dev_delta_U']
            label = f'{value:+.4f}' if abs(value)>=.00005 else (
                '0' if value==0 else f'{value:+.0e}')
        else:
            label = 'Repeat' if q['status']=='duplicate' else 'Invalid'
        a.add_patch(Rectangle((x-.48,y-.44),.96,.88,fc=col,ec='none'))
        a.text(x,y,label,fontsize=6,ha='center',va='center',color=ink)
    for x in (2.5,4.5):
        a.axvline(x,lw=.4,color=grey)
    key(a,[Patch(fc=col,label=label) for col,label in (
        ('#b0e0d5','Switched'),('#e8f2fa','Unchanged'),('#dedfe3','No new rule'))])
    handles = []
    for arm,m,ls in zip(ARMS,('o','+'),('-','--'),strict=True):
        artist, = b.plot(range(4),curves[arm],ls=ls,lw=1,marker=m,mfc='white',
                         color=colors[arm],ms=5 if m=='o' else 3.5,mew=.95,label=NAMES[arm])
        handles.append(artist)
    key(b,handles)
    b.set_xticks(range(4),labels=('Start','1','2','3'))
    b.set_xlim(-.18,3.18)
    b.set_xlabel('Generation')
    b.set_ylabel('Mean utility')
    b.grid(axis='y',lw=.4,color=light)
    b.yaxis.set_major_formatter(ScalarFormatter(useOffset=False))
    b.yaxis.set_major_locator(MaxNLocator(4))
    for i,(arm,_,winner,u) in enumerate(finalists):
        c.plot(u,i,'o',ms=5,mew=.95,mfc=colors[arm] if winner else 'white',mec=colors[arm])
    c.set_ylim(3.55,-.55)
    c.set_yticks(range(4),labels=[NAMES[arm]+'  '+label for arm,label,_,_ in finalists])
    c.set_xlabel('Mean utility')
    c.axhline(1.5,color=grey,lw=.5)
    c.grid(axis='x',lw=.4,color=light)
    c.margins(x=.17)
    c.xaxis.set_major_locator(MaxNLocator(4))
    c.xaxis.set_major_formatter(ScalarFormatter(useOffset=False))
    key(c,[Line2D([],[],color=ink,mfc=fill,marker='o',ls='none',ms=4,label=label)
           for fill,label in ((ink,'Delivered'),('white','Other finalist'))])
    d.set_yticks(range(4),labels=[r['problem']+'  '+str(r['seed']) for r in pairs])
    d.set_ylim(3.55,-.55)
    d.axhline(1.5,color=grey,lw=.5)
    d.axvline(0,lw=.65,color=grey)
    d.grid(axis='x',lw=.4,color=light)
    for i,r in enumerate(pairs):
        x = r['delta_U']
        col = ink if x==0 else colors['gpt' if x>0 else 'mutation']
        d.plot([0,x],[i,i],lw=1.15,color=col)
        d.plot(x,i,'o',ms=4,mew=0,color=col)
    limit = max(abs(r['delta_U']) for r in pairs) or .01
    d.set_xlim(-1.14*limit,1.14*limit)
    d.xaxis.set_major_locator(MaxNLocator(4,symmetric=True))
    d.set_xlabel('Utility difference (GPT minus mutation)')
    scores = report['mock_test_mean_U']
    effect = scores['gpt']-scores['mutation']
    d.text(0,1.078,f'Mean difference  {effect:+.5f}     /     One design block',
           transform=d.transAxes,fontsize=6.4,color=grey)
    out.mkdir(parents=True,exist_ok=True)
    stem = out/'rehearsal'
    fig.canvas.draw()
    if audit:
        from audit_panel_alignment import require_matplotlib_panel_alignment
        require_matplotlib_panel_alignment(fig,json_out=str(stem)+'.alignment.json',
            overlay_svg=str(stem)+'.alignment.svg',tolerance_pt=1.5,
            gutter_tolerance_pt=1.5,strict=True)
    svg = stem.with_suffix('.svg')
    fig.savefig(svg,metadata={'Date':None})
    svg.write_bytes(b'\n'.join(line.rstrip() for line in svg.read_bytes().split(b'\n')))
    fig.savefig(stem.with_suffix('.pdf'),metadata={'CreationDate':None})
    fig.savefig(stem.with_suffix('.png'),dpi=320)
    plt.close(fig)


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=ROOT/'registry/graded/rehearsal-v1.1')
    parser.add_argument('--out',type=Path,default=ROOT/'artifacts/graded/figures/rehearsal-v1.1')
    parser.add_argument('--audit',action='store_true')
    opts = parser.parse_args()
    render(opts.data,opts.out,opts.audit)
