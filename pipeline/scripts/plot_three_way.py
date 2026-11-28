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
    configs = protocol['configs']
    label_map = {'1gpu-baseline': '1 GPU\nBaseline', '1gpu-proposed': '1 GPU\nProposed',
                 '2gpu-proposed': '2 GPUs\nProposed', '2gpu-proposed-32cpu': '2 GPUs\nProposed, 32 CPUs'}
    color_map = {'1gpu-baseline': '#6b7280', '1gpu-proposed': '#16818b', '2gpu-proposed': '#db783b', '2gpu-proposed-32cpu': '#7254a3'}
    for name, cfg in configs.items():
        if name not in label_map:
            label_map[name] = f"{len(cfg['gpus'].split(','))} GPU(s)\nProposed, {cfg['cpu_budget']} CPUs"
            color_map[name] = '#7254a3' if name.startswith('2gpu') else '#599d4f'
        elif protocol.get('cpu_policy') == 'shared' and name in ('1gpu-baseline', '1gpu-proposed', '2gpu-proposed'):
            label_map[name] += f"\n{cfg['cpu_budget']} CPUs"
    labels = [label_map[name] for name in configs]
    colors = [color_map[name] for name in configs]
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.3))
    for i, name in enumerate(configs):
        values = [b['runs'][name]['epochs_per_second'] for b in blocks]
        median = statistics.median(values)
        axes[0].bar(i, median, color=colors[i], alpha=.8)
        axes[0].plot([i + (j-(len(values)-1)/2)*.035 for j in range(len(values))], values, '.', color='black')
        axes[0].text(i, max(values)+.1, f'{median:.3f}', ha='center', fontsize=10)
        axes[1].plot(range(1, len(values)+1), values, 'o-', color=colors[i], label=labels[i].replace('\n', ' '))
    axes[0].set_xticks(range(len(configs)), labels)
    axes[0].set_title('Median throughput; dots show every block')
    axes[1].set_xticks(range(1, len(blocks)+1))
    axes[1].set_xlabel('Randomized block (execution order)')
    axes[1].set_title('Throughput over the measured session')
    axes[1].legend(fontsize=8)
    for ax in axes:
        ax.set_ylim(bottom=0)
        ax.set_ylabel('Verified epochs / second')
        ax.grid(axis='y', alpha=.2)
    budget = '16 allocated CPUs' if protocol.get('cpu_policy') == 'shared' else 'total 16 prover threads'
    if protocol.get('cpu_budget', 16) is None:
        budget = 'CPU allocations labelled per configuration'
    fig.suptitle(args.title + f' — N=1024, {budget}, startup excluded')
    fig.tight_layout()
    fig.savefig(root/'three-way.png', dpi=180)
    plt.close(fig)

    stages = {'Preparation': 'prep_wall_ms', 'Witness load/check': 'proof_load_ms',
              'Prove': 'proof_prove_ms', 'Verify': 'proof_verify_ms', 'Write': 'proof_write_ms'}
    fig, ax = plt.subplots(figsize=(7, 4))
    bottoms = [0.0]*len(configs)
    stage_data = {}
    for label, field in stages.items():
        values = []
        for name in configs:
            rows = [r for path in root.glob(f'trial-*-{name}/epochs.csv') for r in csv.DictReader(path.open())]
            values.append(statistics.mean(float(r[field]) for r in rows))
        stage_data[label] = dict(zip(configs, values))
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
