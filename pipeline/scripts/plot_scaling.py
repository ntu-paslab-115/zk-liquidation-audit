#!/usr/bin/env python3
"""Plot measured GPU counts only; service-stage means are not batch critical paths."""
import argparse,csv,json,statistics
from pathlib import Path
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
p=argparse.ArgumentParser(description=__doc__);p.add_argument('result',type=Path);a=p.parse_args()
if (a.result/'FAILED.txt').exists():raise SystemExit('Incomplete experiment')
blocks=json.loads((a.result/'blocks.json').read_text());protocol=json.loads((a.result/'protocol.json').read_text())
assert len(blocks)==protocol['trials']
counts=protocol['counts'];fig,axes=plt.subplots(1,2,figsize=(11,4))
medians=[];low=[];high=[]
for n in counts:
    values=[b['runs'][f'{n}gpu-shared']['epochs_per_second'] for b in blocks]
    med=statistics.median(values);medians.append(med);low.append(med-min(values));high.append(max(values)-med)
axes[0].errorbar(counts,medians,yerr=[low,high],fmt='o-',capsize=5,color='#177b85',label='Median, min–max')
axes[0].set_xticks(counts);axes[0].set_xlabel('Measured GPU count');axes[0].set_ylabel('Verified epochs / second');axes[0].legend()
axes[0].set_ylim(bottom=0);axes[0].set_title('Same node and total CPU allocation')
stages={'Preparation':'prep_wall_ms','Witness load/check':'proof_load_ms','Prove':'proof_prove_ms','Verify':'proof_verify_ms','Write':'proof_write_ms'}
bottom=[0]*len(counts)
for label,key in stages.items():
    values=[]
    for n in counts:
        rows=[r for f in a.result.glob(f'trial-*-{n}gpu-shared/epochs.csv') for r in csv.DictReader(f.open())]
        values.append(statistics.mean(float(r[key]) for r in rows))
    axes[1].bar([str(n) for n in counts],values,bottom=bottom,label=label)
    bottom=[a+b for a,b in zip(bottom,values)]
axes[1].set_ylabel('Mean service time per epoch (ms)');axes[1].set_xlabel('GPU count');axes[1].set_title('Excludes queueing; stages within one epoch');axes[1].legend(fontsize=8)
fig.tight_layout();fig.savefig(a.result/'scaling-and-stages.png',dpi=180)
