#!/usr/bin/env python3
"""Plot whole-batch observations and the predeclared paired speedup interval."""
import argparse
import json
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

p=argparse.ArgumentParser(description=__doc__);p.add_argument('result',type=Path);a=p.parse_args()
if (a.result/'FAILED.txt').exists(): raise SystemExit('Experiment failed')
stats=json.loads((a.result/'statistics.json').read_text())
pairs=json.loads((a.result/'pairs.json').read_text())
first=pairs[0]; count=len(pairs)
fig,axes=plt.subplots(1,3,figsize=(15,4.5))
for pair in pairs:
    values=[pair[c]['epochs_per_second'] for c in ('baseline','optimized')]
    axes[0].plot([0,1],values,'o-',color='#177b85',alpha=.65,markersize=5)
labels=[f"{label}: {first[c]['placement']}\n{first[c]['prover_workers']} prover(s) × {first[c]['prover_threads']} threads"
        for label,c in [('Before','baseline'),('After','optimized')]]
axes[0].set_xticks([0,1],labels)
axes[0].set_xlim(-.3,1.3);axes[0].set_ylim(bottom=0);axes[0].set_ylabel('Verified epochs / second')
axes[0].set_title(f"Same {first['baseline']['gpu_count']} GPUs / {first['baseline']['total_prover_threads']} prover threads")
for config,color in [('baseline','#697d99'),('optimized','#177b85')]:
    axes[1].plot(range(1,count+1),[p[config]['epochs_per_second'] for p in pairs],
                 'o-',color=color,label=config)
axes[1].set_ylim(bottom=0);axes[1].set_xlabel('Pair in execution order')
axes[1].set_ylabel('Verified epochs / second');axes[1].legend(fontsize=8)
axes[1].set_title('Throughput changes during the run')
ci=stats['paired_percentile_bootstrap_95ci']; mean=stats['geometric_mean_speedup']
axes[2].axhline(1,color='#697d99',linestyle='--',label='No speedup')
axes[2].axhspan(*ci,color='#177b85',alpha=.15,label='95% CI of geometric mean')
axes[2].axhline(mean,color='#177b85',label=f'Geometric mean: {mean:.3f}×')
axes[2].plot(range(1,count+1),stats['per_pair_speedups'],'o',color='#b66231',label='Whole-batch paired ratio')
axes[2].set_ylim(bottom=.9);axes[2].set_xlabel('Pair');axes[2].set_ylabel('Throughput speedup')
axes[2].legend(fontsize=8)
axes[2].set_title(f"Exact paired two-sided p = {stats['exact_paired_permutation_two_sided_p']:.4g}")
for ax in axes[1:]: ax.set_xticks(range(1,count+1))
for ax in axes: ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
fig.suptitle(f"N={first['baseline']['n']}; {first['baseline']['epochs']} epochs per batch; {count} pairs; persistent warmed workers")
fig.tight_layout();fig.savefig(a.result/'paired-comparison.png',dpi=180)
