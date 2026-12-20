"""Fixed published contrasts, by problem and seed. No solver, imputation or smoothing."""
import argparse
import json
from pathlib import Path

from scripts.graded_cross import COSTS, PROBLEMS, PUBLIC, SEEDS, verify
from scripts.graded_public import ROOT, need


def render(data, out, audit=False):
    import matplotlib as mpl
    mpl.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.ticker import MaxNLocator, ScalarFormatter

    rows=data['paired']
    stats=data['contrasts']
    colors={'delta':'#213E57','M':'#067D71','E':'#B7542C'}
    ink='#19364B'
    grey='#607887'
    light='#D5E0E7'
    mpl.rcParams.update({'font.family':'sans-serif','font.sans-serif':['Arial','DejaVu Sans'],
        'font.size':7,'axes.labelsize':7,'xtick.labelsize':6.3,'ytick.labelsize':6.3,
        'axes.labelcolor':ink,'xtick.color':ink,'ytick.color':ink,'text.color':ink,
        'axes.spines.left':False,'axes.spines.right':False,'axes.spines.top':False,
        'axes.linewidth':.55,'axes.edgecolor':grey,'xtick.major.size':2,
        'xtick.major.width':.5,'ytick.major.size':0,'svg.fonttype':'none',
        'svg.hashsalt':'FX-20261219','pdf.fonttype':42,'ps.fonttype':42})
    figure_inches=(180/25.4,119/25.4)
    fig,axes=plt.subplots(2,2,figsize=figure_inches)
    fig.subplots_adjust(left=.104,right=.978,top=.889,bottom=.106,wspace=.265,hspace=.845)
    paired=[r for r in rows if r['C']==600]
    series=[r for r in stats if r['problem'] in PROBLEMS]
    limits=[max(abs(r['delta']) for r in paired),
            max(abs(r[k]) for r in series for k in ('delta','M','E'))]
    for row in (0,1):
        width=limits[row] or .01
        for col,problem in enumerate(PROBLEMS):
            ax=axes[row,col]
            ax.set_axisbelow(True)
            ax.grid(axis='y',color=light,linewidth=.42)
            ax.axhline(0,color=grey,lw=.65,zorder=1)
            ax.set_ylim(-width*1.20,width*1.20)
            ax.yaxis.set_major_locator(MaxNLocator(nbins=4,symmetric=True,steps=[1,2,2.5,5,10]))
            ax.yaxis.set_major_formatter(ScalarFormatter(useOffset=False))
            ax.yaxis.get_major_formatter().set_scientific(False)
            letter='abcd'[row*2+col]
            title=problem+('  |  Paired endpoint differences' if row==0 else '  |  Effects by cost limit')
            ax.text(-.163,1.145,letter,transform=ax.transAxes,fontsize=9,fontweight='bold',va='baseline')
            ax.text(0,1.145,title,transform=ax.transAxes,fontsize=7.5,fontweight='bold',va='baseline')
            if row==0:
                points=[r for r in paired if r['problem']==problem]
                need([p['seed'] for p in points]==list(SEEDS),'paired_seeds')
                x=list(range(1,9))
                y=[r['delta'] for r in points]
                ax.vlines(x,0,y,color='#75909E',linewidth=1.15,zorder=2)
                ax.scatter(x,y,marker='o',s=16,color=colors['delta'],linewidths=0,zorder=3)
                ax.set_xticks(x,[str(i) for i in SEEDS])
                ax.set_xlim(.48,8.52)
                ax.set_ylabel('Utility difference (GG − SS)')
                ax.set_xlabel('Paired seed')
            else:
                xs=[r for r in series if r['problem']==problem]
                need([p['C'] for p in xs]==list(COSTS),'registered_costs')
                for field,style,marker,radius,fill in [('delta','-','o',4.7,'white'),
                                                       ('M','--','s',3.4,colors['M']),
                                                       ('E',':','+',5,colors['E'])]:
                    ax.plot(COSTS,[z[field] for z in xs],color=colors[field],ls=style,
                            lw=1.05,marker=marker,markersize=radius,markeredgewidth=.95,
                            markerfacecolor=fill,zorder=2 if field=='delta' else 3)
                ax.set_xticks(COSTS)
                ax.set_xlim(36,624)
                ax.set_xlabel('Cost limit, C')
                ax.set_ylabel('Mean utility difference')
    fig.legend(handles=[Line2D([],[],color=colors['delta'],lw=1.05,marker='o',ms=4.7,mfc='white',
                               label='Both components (GG − SS)'),
                        Line2D([],[],color=colors['M'],ls='--',lw=1.05,marker='s',ms=3.4,
                               label='M, averaged over E'),
                        Line2D([],[],color=colors['E'],ls=':',lw=1.05,marker='+',ms=5,
                               label='E, averaged over M')],
               loc='center',bbox_to_anchor=(.535,.476),ncol=3,fontsize=6.75,frameon=False,
               handlelength=2.8,handletextpad=.6,columnspacing=2.3)
    out.mkdir(exist_ok=True,parents=True)
    dest=out/'cross'
    fig.canvas.draw()
    if audit:
        from audit_panel_alignment import require_matplotlib_panel_alignment
        require_matplotlib_panel_alignment(fig,json_out=str(dest)+'.alignment.json',
            overlay_svg=str(dest)+'.alignment.svg',tolerance_pt=1.5,
            gutter_tolerance_pt=1.5,strict=True)
    svg=dest.with_suffix('.svg')
    fig.savefig(svg,metadata={'Date':None})
    svg.write_bytes(b'\n'.join(s.rstrip() for s in svg.read_bytes().split(b'\n')))
    fig.savefig(dest.with_suffix('.pdf'),metadata={'CreationDate':None})
    fig.savefig(dest.with_suffix('.png'),dpi=600)
    fig.savefig(dest.with_suffix('.tiff'),dpi=600,pil_kwargs={'compression':'tiff_lzw'})
    plt.close(fig)


def from_panel(folder):
    from scripts.graded_public import read_table
    verify(folder)
    stats=json.loads((folder/'summary.json').read_bytes())['analysis']
    return dict(paired=read_table(folder/'paired.csv'),contrasts=stats['contrasts'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=PUBLIC)
    parser.add_argument('--out',type=Path,default=ROOT/'artifacts/graded/figures/cross-v1')
    parser.add_argument('--audit',action='store_true')
    args=parser.parse_args()
    render(from_panel(args.data),args.out,args.audit)
