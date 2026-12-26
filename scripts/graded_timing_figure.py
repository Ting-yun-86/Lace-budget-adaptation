"""Paired GG differences by seed at observed costs, with the two timing terms."""
import argparse
import json
from pathlib import Path
from statistics import fmean

from scripts import graded_timing as gt
from scripts.graded_public import need, read_table


def values(folder):
    gt.verify(folder)
    rows = read_table(folder/'paired.csv')
    stats = json.loads((folder/'summary.json').read_bytes())['analysis']
    index = {(r['cohort'], r['problem'], r['seed']): r for r in rows}
    need(set(index) == set(gt.grid()) and len(rows) == 48, 'figure_pairs')
    return index, stats


def render(folder, out, audit=False):
    import matplotlib as mpl
    mpl.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle

    index, stats = values(folder)
    mpl.rcParams.update({
        'font.family': 'sans-serif', 'font.sans-serif': ['Arial', 'DejaVu Sans'],
        'font.size': 7, 'svg.fonttype': 'none', 'pdf.fonttype': 42, 'ps.fonttype': 42,
        'svg.hashsalt': 'GT-v1-20261221', 'axes.spines.top': False, 'axes.spines.right': False,
        'axes.linewidth': .6, 'legend.frameon': False})
    width, height = 510, 408
    fig = plt.figure(figsize=(7.08661417, 5.66929134), facecolor='white')  # 180 x 144 mm
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set(xlim=(0, width), ylim=(height, 0))
    ax.set_axis_off()
    ink, muted, rule = '#18374A', '#526A76', '#C9D6DB'
    scale = ['#9A461F', '#F4D9C7', '#F1F4F5', '#C1E4DF', '#006B66']
    text_colors = ['white', '#813B1E', '#627581', '#045951', 'white']

    def label(x, y, text, *, align='left', color=ink, size=7, bold=False):
        ax.text(x, y, text, va='center', ha=align, color=color, fontsize=size,
                fontweight='bold' if bold else 'normal')

    def tile(x, y, color, w=27, h=11.6):
        ax.add_patch(Rectangle((x-w/2, y-h/2), w, h, ec='none', fc=color))

    def band(v):
        if v == 0:
            return 2
        return 2 + (1 if v > 0 else -1) * (1 + int(abs(v) >= .05))

    label(12, 13, 'GG pressure effects by seed', size=10, bold=True)
    label(498, 13, 'Utility difference   /   pressure on − off', align='right', color=muted, size=7.2)
    for i, text in enumerate(['≤ −0.05', '−0.05 < Δ < 0', 'Exact tie', '0 < Δ < +0.05', '≥ +0.05']):
        x = 20 + i*99
        tile(x, 32, scale[i], w=15, h=9.5)
        label(x, 32, ['−','−','0','+','+'][i], color=text_colors[i], align='center', bold=True)
        label(x+12, 32, text, size=6.9)

    metrics = [('d150','C = 150'),('d300','C = 300'),('d320','C = 320'),
               ('carry','Carry'),('on_early','Continue')]
    for block, (cohort, seeds) in enumerate(gt.COHORTS.items()):
        y0 = 53 + block*167
        title = 'Original seeds' if cohort == 'original' else 'New seeds'
        label(12, y0, title, size=7.7, bold=True)
        label(498, y0, 'Mean', size=6.6, color=muted, align='right', bold=True)
        for col, seed in enumerate(seeds):
            label(123+28.3*col, y0, str(seed), align='center', size=6.7, bold=True)
        ax.plot([12,498], [y0+7]*2, lw=.5, color=rule)
        for i,p in enumerate(gt.ec.PROBLEMS):
            base = y0+15+i*72
            label(12,base+13.6,p,bold=True,size=7.2)
            for j,(field, title) in enumerate(metrics):
                y = base+j*13+(3 if j>2 else 0)
                label(100, y, title, align='right', bold=j==2, color=ink if j<=2 else muted, size=6.9)
                data = [index[cohort,p,s][field] for s in seeds]
                mean = fmean(data)
                need(abs(stats[cohort][p]['means'][field]-mean)<1e-12,'figure_average')
                for col,v in enumerate(data):
                    x = 123+28.3*col
                    k = band(v)
                    tile(x, y, scale[k])
                    label(x, y, ['−','−','0','+','+'][k], color=text_colors[k],
                          align='center', size=7.4, bold=k!=2)
                printed = f'{mean:+.4f}'.replace('-', '−') if mean else '0'
                if 0 < abs(mean) < .00005:
                    printed = f'{mean:+.1e}'.replace('-', '−')
                label(498,y,printed,align='right',bold=j==2, size=6.8)
        if block == 0:
            ax.plot([12,498], [y0+154]*2, lw=.5, color=rule)
    ax.plot([12,498], [373]*2, lw=.5, color=rule)
    label(12, 384, 'Carry + Continue = change in the on − off difference from 150 to 320.', bold=True, size=7)
    label(12, 397, 'Carry measures the change with pressure removed after 150. Continue measures the extra effect of keeping it on.', color=muted, size=6.8)
    out.mkdir(exist_ok=True, parents=True)
    dest = out/'gg-timing'
    save(fig, dest, audit, plt)
    cap_plot(folder, out, audit, plt)


def cap_plot(folder, out, audit, plt):
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    from scripts import graded_timing_caps as caps

    data = caps.verify(folder)
    ink, muted, band = '#18374A', '#526A76', '#C9DFE8'
    fig, axes = plt.subplots(2, 1, figsize=(7.08661417, 4.72440945))  # 180 x 120 mm
    fig.subplots_adjust(left=.106, right=.966, bottom=.134, top=.827, hspace=.5)
    fig.text(.026, .949, 'GG pressure effects across spending caps', size=10, weight='bold', color=ink)
    handles = [Line2D([0],[0], color=ink, lw=1.3, label='Mean of 24 paired differences'),
               Patch(facecolor=band, edgecolor='none', label='Range when omitting one seed'),
               Line2D([0],[0], color=ink, marker='o', markersize=4.7, ls='none',
                      label='Registered exact payment')]
    fig.legend(handles=handles, ncol=3, loc='upper left', bbox_to_anchor=(.024,.93),
               borderaxespad=0, columnspacing=2.2, fontsize=7.1, labelcolor=muted)
    for i, (ax, group) in enumerate(zip(axes, gt.COHORTS, strict=True)):
        sub = [r for r in data if r['cohort']==group]
        x = [r['cap'] for r in sub]
        need(x == list(caps.CAPS) and min(r['loo_min'] for r in sub)>-.045 and
             max(r['loo_max'] for r in sub)<.045, 'axis_range')
        title = 'Original seeds  /  4501–4512' if i == 0 else 'New seeds  /  4601–4612'
        ax.text(-.089, 1.08, 'ab'[i], transform=ax.transAxes, color=ink, size=9, weight='bold')
        ax.set_title(title, loc='left', color=ink, size=8, weight='bold', pad=7)
        ax.set_title('Positive favors on     ·     Negative favors off',
                     loc='right', color=muted, size=7, pad=7)
        ax.set(xlim=(128,342), ylim=(-.045,.045))
        ax.set_xticks([130,150,180,210,240,270,300,320,340])
        ax.set_yticks([-.04,-.02,0,.02,.04], ['−0.04','−0.02','0','0.02','0.04'])
        ax.set_ylabel('Utility difference', color=ink, labelpad=5)
        ax.tick_params(axis='both', colors=muted, width=.6, length=2.8, labelsize=7, pad=3)
        for spine in ('bottom','left'):
            ax.spines[spine].set_color(muted)
        ax.set_axisbelow(True)
        ax.grid(axis='y', color='#DFE8EB', linewidth=.45)
        ax.fill_between(x, [r['loo_min'] for r in sub], [r['loo_max'] for r in sub],
                        step='post', color=band, lw=0)
        ax.axhline(0, color=muted, linewidth=.6)
        ax.step(x, [r['delta'] for r in sub], where='post', color=ink, lw=1.2)
        for c in gt.TARGETS:
            d = sub[x.index(c)]['delta']
            ax.axvline(c, color=muted, ls=(0,(2,3)), lw=.55, zorder=1.5)
            ax.plot(c,d,'o',markerfacecolor=ink, markeredgecolor='white',
                    markersize=5.5, markeredgewidth=.75, zorder=3)
        for label in ax.get_xticklabels():
            if int(label.get_text()) in gt.TARGETS:
                label.set_color(ink)
                label.set_weight('bold')
    axes[-1].set_xlabel('Spending cap  /  last complete batch at or below the cap', color=ink, labelpad=7)
    save(fig, out/'gg-caps', audit, plt)


def save(fig, dest, audit, plt):
    fig.canvas.draw()
    if audit:
        from audit_panel_alignment import require_matplotlib_panel_alignment
        require_matplotlib_panel_alignment(fig, json_out=str(dest)+'.alignment.json',
                overlay_svg=str(dest)+'.alignment.svg', tolerance_pt=1.5,
                gutter_tolerance_pt=1.5, strict=True)
    fig.savefig(dest.with_suffix('.pdf'),metadata={'CreationDate':None})
    svg = dest.with_suffix('.svg')
    fig.savefig(svg,metadata={'Date':None})
    # Keep Matplotlib's editable vector output clean in source control.
    svg.write_bytes(b'\n'.join(line.rstrip() for line in svg.read_bytes().split(b'\n')))
    fig.savefig(dest.with_suffix('.png'),dpi=600)
    fig.savefig(dest.with_suffix('.tiff'),dpi=600,pil_kwargs={'compression':'tiff_lzw'})
    preview = 'preview.png' if dest.name == 'gg-timing' else 'caps-preview.png'
    fig.savefig(dest.parent/preview,dpi=300)
    plt.close(fig)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,default=gt.PUBLIC)
    parser.add_argument('--out',type=Path,default=gt.ROOT/'artifacts/graded/figures/gg-timing-v1')
    parser.add_argument('--audit',action='store_true')
    args = parser.parse_args()
    render(args.data,args.out,args.audit)
