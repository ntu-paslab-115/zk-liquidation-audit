#!/usr/bin/env python3
"""Show all randomized blocks and the paired speedup, including time drift."""
import argparse,json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
p=argparse.ArgumentParser(description=__doc__);p.add_argument('result',type=Path);a=p.parse_args()
blocks=json.loads((a.result/'blocks.json').read_text());stats=json.loads((a.result/'statistics.json').read_text())['2gpu-shared']
fig,axes=plt.subplots(1,2,figsize=(11,4));x=range(1,len(blocks)+1)
for name in blocks[0]['runs']:
    axes[0].plot(x,[b['runs'][name]['epochs_per_second'] for b in blocks],'o-',label=name)
axes[0].set_ylabel('Verified epochs / second');axes[0].set_ylim(bottom=0);axes[0].legend(fontsize=8)
axes[0].set_title('Every block, in execution order')
axes[1].plot(x,stats['per_pair_speedups'],'o-',color='#177b85',label='2-GPU / 1-GPU paired ratio')
axes[1].axhspan(*stats['paired_percentile_bootstrap_95ci'],alpha=.15,color='#177b85',label='95% CI of geometric mean')
axes[1].axhline(1,color='gray',linestyle='--');axes[1].set_ylim(bottom=.9)
axes[1].set_ylabel('Speedup');axes[1].legend(fontsize=8)
axes[1].set_title(f"Mean {stats['geometric_mean_speedup']:.3f}×; exact p={stats['exact_paired_permutation_two_sided_p']:.5f}")
for ax in axes:ax.set_xlabel('Randomized block');ax.set_xticks(list(x));ax.grid(axis='y',alpha=.2)
fig.tight_layout();fig.savefig(a.result/'stability.png',dpi=180)
