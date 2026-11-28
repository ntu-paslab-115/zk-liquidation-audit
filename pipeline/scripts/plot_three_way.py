#!/usr/bin/env python3
"""Plot all three measured configurations and all fixed randomized blocks."""
import argparse
import csv
import json
from pathlib import Path
import statistics

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from three_way import CONFIGS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('result', type=Path)
    parser.add_argument('--title', required=True)
    args = parser.parse_args()
    root = args.result
    protocol = json.loads((root/'protocol.json').read_text())
    blocks = json.loads((root/'blocks.json').read_text())
    if (root/'FAILED.txt').exists() or len(blocks) != protocol['trials']:
        parser.error('Require a complete fixed experiment')
    labels = ['1 GPU\nBaseline', '1 GPU\nProposed', '2 GPUs\nProposed']
    colors = ['#6b7280', '#16818b', '#db783b']
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.3))
    for i, name in enumerate(CONFIGS):
        values = [b['runs'][name]['epochs_per_second'] for b in blocks]
        median = statistics.median(values)
        axes[0].bar(i, median, color=colors[i], alpha=.8)
        axes[0].plot([i + (j-(len(values)-1)/2)*.035 for j in range(len(values))], values, '.', color='black')
        axes[0].text(i, max(values)+.1, f'{median:.3f}', ha='center', fontsize=10)
        axes[1].plot(range(1, len(values)+1), values, 'o-', color=colors[i], label=labels[i].replace('\n', ' '))
    axes[0].set_xticks(range(3), labels)
    axes[0].set_title('Median throughput; dots show every block')
    axes[1].set_xticks(range(1, len(blocks)+1))
    axes[1].set_xlabel('Randomized block (execution order)')
    axes[1].set_title('Throughput over the measured session')
    axes[1].legend(fontsize=8)
    for ax in axes:
        ax.set_ylim(bottom=0)
        ax.set_ylabel('Verified epochs / second')
        ax.grid(axis='y', alpha=.2)
    fig.suptitle(args.title + ' — N=1024, total 16 prover threads, startup excluded')
    fig.tight_layout()
    fig.savefig(root/'three-way.png', dpi=180)
    plt.close(fig)

    stages = {'Preparation': 'prep_wall_ms', 'Witness load/check': 'proof_load_ms',
              'Prove': 'proof_prove_ms', 'Verify': 'proof_verify_ms', 'Write': 'proof_write_ms'}
    fig, ax = plt.subplots(figsize=(7, 4))
    bottoms = [0.0]*3
    stage_data = {}
    for label, field in stages.items():
        values = []
        for name in CONFIGS:
            rows = [r for path in root.glob(f'trial-*-{name}/epochs.csv') for r in csv.DictReader(path.open())]
            values.append(statistics.mean(float(r[field]) for r in rows))
        stage_data[label] = dict(zip(CONFIGS, values))
        ax.bar(labels, values, bottom=bottoms, label=label)
        bottoms = [b+v for b,v in zip(bottoms, values)]
    ax.set_ylabel('Mean service time per epoch (ms)')
    ax.set_title(args.title + '\nStages exclude queueing; not batch critical path', fontsize=11)
    ax.legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(root/'stages.png', dpi=180)
    plt.close(fig)
    (root/'stage-means.json').write_text(json.dumps(stage_data, indent=2)+'\n')


if __name__ == '__main__':
    main()
