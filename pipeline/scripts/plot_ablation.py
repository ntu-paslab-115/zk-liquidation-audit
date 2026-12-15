#!/usr/bin/env python3
"""Render the paired batch measurements and Nsight Systems GPU timeline."""
import argparse
from collections import defaultdict
import csv
import gzip
import json
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

INK, GRAY, TEAL, BLUE, GOLD = '#142e40', '#536977', '#00796e', '#2366a1', '#b9521e'
plt.rcParams.update({'font.size': 10, 'text.color': INK, 'axes.labelcolor': INK,
                     'xtick.color': GRAY, 'ytick.color': INK, 'axes.spines.top': False,
                     'axes.spines.right': False, 'axes.spines.left': False,
                     'axes.edgecolor': '#bdcbd2', 'ytick.major.size': 0,
                     'pdf.fonttype': 42})


def save(fig, path):
    for suffix in ['.png', '.pdf']:
        fig.savefig(path.with_suffix(suffix), dpi=200, bbox_inches='tight', pad_inches=.18)
    plt.close(fig)


def throughput(root):
    data = json.loads((root/'statistics.json').read_text())['batch_medians']
    with (root/'batches.csv').open() as f:
        batches = list(csv.DictReader(f))
    fig, ax = plt.subplots(figsize=(9, 4.45))
    labels = ['(a)  Sequential', '(b)  Overlap', '(c)  Phased', '(c)  Phased',
              '(c)  Phased', '(c)  Phased', '(d)  Full pipeline']
    cases = ['a', 'b', 'c1', 'c2', 'c4', 'c8', 'd']
    for i, name in enumerate(cases):
        r = data[name]
        y = 6-i
        color = {'a': GRAY, 'b': GOLD, 'd': BLUE}.get(name, TEAL)
        sample = [float(b['epochs_s']) for b in batches if b['case'] == name]
        ax.barh(y, r['epochs_s'], height=.55, color=color, alpha=.18)
        ax.scatter(sample, [y + (j-3.5)*.052 for j in range(len(sample))], s=16, lw=.4,
                   edgecolor='white', color=color)
        ax.vlines(r['epochs_s'], y-.275, y+.275, color=color, lw=2.3)
        ax.text(10.55, y, f"{r['epochs_s']:.3f}", ha='right', va='center', fontweight='bold')
        ax.text(12.15, y, f"{r['relative_to_a']['speedup']:.3f}×", ha='right', va='center', color=color)
        labels[i] += f"    {r['k']} × {r['threads']:>2}"
    ax.set_yticks(range(6, -1, -1), labels)
    ax.set_xlim(0, 12.22)
    ax.set_xticks(range(0, 11, 2))
    ax.set_ylim(-.65, 6.9)
    ax.grid(axis='x', linewidth=.5, alpha=.32)
    ax.set_axisbelow(True)
    ax.set_xlabel('Verified epochs per second')
    ax.set_title('Single-GPU ablation   /   H100 · 1,024 accounts · 16 CPUs', loc='left',
                 fontsize=14, weight='bold', pad=14)
    for x, text in [(10.55, 'Median'), (12.15, 'Speedup')]:
        ax.text(x, 6.64, text, color=GRAY, fontsize=9, ha='right')
    fig.text(.02, -.04, 'Rows show provers × threads. Each point is one 48-epoch batch. '
             'Speedup is the paired geometric mean vs. (a).', color=GRAY, fontsize=9)
    save(fig, root/'ablation')


def timeline(root):
    stats = json.loads((root/'kernel-statistics.json').read_text())
    lanes = defaultdict(list)
    with gzip.open(root/'kernels.csv.gz', 'rt') as f:
        for r in csv.DictReader(f):
            if r['role'] == 'prep':
                continue
            a, b = int(r['start_ns']), int(r['end_ns'])
            lanes[r['case'], r['role']].append((a/1e6, b/1e6))
    # Merge overlapping streams within a PID before plotting. Preserve all gaps.
    for key, ranges in lanes.items():
        merged = []
        for a, b in ranges:
            if merged and merged[-1][1] >= a:
                merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
            else:
                merged.append((a, b))
        lanes[key] = [(a, b-a) for a, b in merged]
    slices = defaultdict(list)
    with (root/'context-slices.csv').open() as f:
        for r in csv.DictReader(f):
            slices[r['case'], r['role']].append((int(r['start_ns']) / 1e6,
                    (int(r['end_ns']) - int(r['start_ns'])) / 1e6))
    fig, axes = plt.subplots(3, 1, figsize=(10, 6.8), gridspec_kw={'height_ratios':[1, 3, 3]})
    fig.subplots_adjust(hspace=.82)
    colors = [TEAL, BLUE, GOLD, '#764f94', '#47723e', '#974968', '#13728b', '#615b44']
    left, right = 530, 562
    for ax, case, label, zoom in [
            (axes[0], 'a', '(a)   1 prover × 16 threads', False),
            (axes[1], 'd', '(d)   8 provers × 2 threads', False),
            (axes[2], 'd', '(d)   GPU context scheduling, 32 ms detail', True)]:
        s = stats[case]
        k = len(s['provers'])
        for i in range(k):
            key = case, f'P{i+1}'
            ax.broken_barh(lanes[key], (i-.36, .72),
                           facecolors='#dce4e9' if zoom else colors[i],
                           edgecolors='none', rasterized=not zoom)
            if zoom:
                ax.broken_barh(slices[key], (i-.26, .52), facecolors=colors[i], edgecolors='none')
        ax.set_yticks(range(k), [f'P{i+1}' for i in range(k)], fontsize=8)
        ax.set_ylim(k-.5, -.5)
        ax.set_xlim((left, right) if zoom else (0, s['duration_ns']/1e6))
        ax.set_axisbelow(True)
        ax.grid(axis='x', lw=.5, alpha=.4)
        ax.set_title(label, loc='left', weight='bold', fontsize=11)
        detail = (f"{100*s['prover_duty']:.1f}% of batch inside prover kernel intervals" if not zoom
                  else f"Cross-PID context overlap in full batch   {s['context_overlap_ns']} ns")
        ax.set_title(detail, loc='right', color=GRAY, fontsize=9)
        if ax is axes[1]:
            ax.axvspan(left, right, facecolor=GOLD, edgecolor=GOLD, alpha=.25)
    axes[2].set_xlabel('Time from start of each profiled batch (ms)')
    fig.suptitle('H100 kernel intervals and GPU context switches', x=.124, ha='left', fontsize=15, weight='bold')
    fig.text(.125, -.058, 'Nsight Systems  ·  16 epochs per batch  ·  One row per prover process.\n'
             'In the detail view, gray marks kernel start-to-end intervals. Color marks scheduled GPU contexts.',
             fontsize=9, color=GRAY, linespacing=1.5)
    save(fig, root/'timeline')


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('root', type=Path)
    args = cli.parse_args()
    throughput(args.root)
    if (args.root/'kernel-statistics.json').exists():
        timeline(args.root)
