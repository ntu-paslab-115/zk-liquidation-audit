#!/usr/bin/env python3
"""Plot the completed Nano 5 trials; error bars are observed min/max, not confidence intervals."""
import argparse
import csv
import json
from pathlib import Path
import statistics
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('result',type=Path)
a=p.parse_args()
if (a.result/'FAILED.txt').exists():
    raise SystemExit('Refusing to plot a failed job as a successful benchmark')
data=json.loads((a.result/'comparison.json').read_text())
configs=[c for c in ['serial-1gpu','pipeline-1gpu','pipeline-2gpu'] if c in data]
labels={'serial-1gpu':'1 GPU\nSerial','pipeline-1gpu':'1 GPU\nPipeline','pipeline-2gpu':'2 GPUs\nPipeline'}
fig,axes=plt.subplots(1,2,figsize=(10,4))
labels={c:labels[c]+f"\n({data[c]['trials']} trial{'s' if data[c]['trials']!=1 else ''})" for c in configs}
vals=[data[c]['epochs_s_median'] for c in configs]
axes[0].bar([labels[c] for c in configs],vals,color=['#697d99','#177b85','#b66231'][:len(configs)])
axes[0].errorbar(range(len(configs)),vals,fmt='none',color='black',capsize=4,
 yerr=[[data[c]['epochs_s_median']-data[c]['epochs_s_min'] for c in configs],
       [data[c]['epochs_s_max']-data[c]['epochs_s_median'] for c in configs]])
for i,v in enumerate(vals): axes[0].text(i,v*1.04,f'{v:.3f}',ha='center')
axes[0].set_ylim(0,max(vals)*1.25);axes[0].set_ylabel('Epochs / second')
axes[0].set_title('H100; N=1024; 8 epochs / trial')
for i,c in enumerate(configs):
 rows=[r for file in a.result.glob(f'*-{c}-epochs.csv') for r in csv.DictReader(file.open())]
 latency=[float(r['end_ms'])-float(r['start_ms']) for r in rows]
 axes[1].bar(i,statistics.median(latency),color=['#697d99','#177b85','#b66231'][i])
 axes[1].text(i,statistics.median(latency)*1.04,f'{statistics.median(latency):.1f}',ha='center')
axes[1].set_xticks(range(len(configs)),[labels[c] for c in configs]);axes[1].set_ylabel('Epoch latency (ms)')
axes[1].set_title('Median latency, including internal queue')
axes[1].margins(y=.2)
for ax in axes: ax.grid(axis='y',alpha=.2); ax.set_axisbelow(True)
fig.tight_layout();fig.savefig(a.result/'comparison.png',dpi=180)
