#!/usr/bin/env python3
"""Plot every measured fresh-process startup pair; no GPU execution."""
import argparse
import json
from pathlib import Path
import statistics

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('result', type=Path)
    args = parser.parse_args()
    pairs = json.loads((args.result / 'pairs.json').read_text())
    protocol = json.loads((args.result / 'protocol.json').read_text())
    if len(pairs) != protocol['trials'] or not pairs:
        parser.error('Require all predeclared pairs')
    times = [[pair[name]['cold_elapsed_ms'] / 1000
              for name in ('baseline', 'optimized')] for pair in pairs]
    fig, ax = plt.subplots(figsize=(7, 4))
    for index, values in enumerate(times):
        ax.plot([0, 1], values, 'o-', color='#177b85', alpha=.3,
                label='Individual paired run' if index == 0 else None)
    medians = [statistics.median(values[i] for values in times) for i in range(2)]
    ax.plot([0, 1], medians, 'o-', color='#177b85', linewidth=2, label='Median')
    ax.set_xticks([0, 1], ['Serial startup', 'Parallel startup'])
    ax.set_xlim(-.2, 1.2)
    ax.set_ylim(bottom=0)
    ax.set_ylabel(f"Startup through {protocol['epochs']} verified epochs (seconds)")
    gpu_count = len(protocol['gpus'].split(','))
    threads = gpu_count * protocol['prover_threads']
    ax.set_title(f"Same {gpu_count} GPUs / {threads} prover threads; {len(pairs)} paired runs")
    ax.grid(axis='y', alpha=.2)
    ax.legend()
    fig.tight_layout()
    fig.savefig(args.result / 'cold-start.png', dpi=180)
    plt.close(fig)


if __name__ == '__main__':
    main()
