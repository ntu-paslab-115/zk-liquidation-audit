#!/usr/bin/env python3
"""Plot measured throughput and host-stage timelines; no simulated GPU scaling."""
import argparse
import csv
import json
from pathlib import Path
import statistics
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
p=argparse.ArgumentParser(); p.add_argument('results',nargs='+'); p.add_argument('--out',required=True)
a=p.parse_args(); paths=[Path(s) for s in a.results]
fig,axes=plt.subplots(1,len(paths),figsize=(5*len(paths),4),squeeze=False)
for ax,path in zip(axes[0],paths):
    d=json.loads((path/'comparison.json').read_text())
    med=[d['serial_epochs_s_median'],d['pipeline_epochs_s_median']]
    ranges=[d['serial_epochs_s_range'],d['pipeline_epochs_s_range']]
    bars=ax.bar(['Serial','Pipeline'],med,color=['#63758b','#177b85'])
    ax.errorbar([0,1],med,yerr=[[m-r[0] for m,r in zip(med,ranges)],
                              [r[1]-m for m,r in zip(med,ranges)]],fmt='none',color='black',capsize=4)
    ax.set_ylabel('Epochs / second'); ax.grid(axis='y',alpha=.2); ax.set_axisbelow(True)
    title='Preparation only' if d['backend']=='none' else f"{d['backend'].upper()} proving"
    ax.set_title(f"{title}; N={d['n']}; {d['gpu_count']} GPU\n{d['speedup_ratio_of_medians']:.3f}x median throughput")
    ax.bar_label(bars,fmt='%.2f',padding=4); ax.set_ylim(0,max(r[1] for r in ranges)*1.2)
fig.tight_layout(); prefix=Path(a.out); prefix.parent.mkdir(parents=True,exist_ok=True)
for ext in ('png','pdf'): fig.savefig(str(prefix)+'.'+ext,dpi=180)
plt.close(fig)
# Host intervals show overlap of preprocessing and proof service. They are not CUDA kernel traces.
path=next((p for p in paths if json.loads((p/'comparison.json').read_text())['backend']!='none'),paths[0])
fig,axes=plt.subplots(2,1,figsize=(10,5))
for ax,mode in zip(axes,['serial','pipeline']):
    rows=list(csv.DictReader(open(path/f'trial-0-{mode}-epochs.csv')))
    for r in rows:
        begin=float(r['start_ms']); ready=float(r['prepared_ms'])
        ax.broken_barh([(begin,ready-begin)],(1.1,.7),facecolors='#177b85')
        if 'prove_start_ms' in r:
            begin=float(r['prove_start_ms']); end=float(r['end_ms'])
            ax.broken_barh([(begin,end-begin)],(.1,.7),facecolors='#b66231')
    ax.set_yticks([.45,1.45],['Prove + verify','Prepare']); ax.set_title(mode.capitalize())
    ax.set_xlabel('Time since measured batch start (ms)'); ax.grid(axis='x',alpha=.2)
fig.suptitle('Host service intervals (trial 0; not kernel-level GPU profiling)')
fig.tight_layout()
for ext in ('png','pdf'): fig.savefig(str(prefix)+'-timeline.'+ext,dpi=180)
# Serial stage means form a non-overlapping breakdown; pipeline stage sums would double-count overlap.
fig,axes=plt.subplots(1,len(paths),figsize=(5*len(paths),5),squeeze=False)
colors=['#697d99','#177b85','#cf9b58','#927bab','#b66231','#76843c','#aaaaaa']
for ax,path in zip(axes[0],paths):
    d=json.loads((path/'comparison.json').read_text())
    rows=[r for file in path.glob('*-serial-epochs.csv') for r in csv.DictReader(file.open())]
    groups=[('JSON + host staging',['prep_load_ms']),('GPU preparation span',['prep_gpu_ms']),
            ('Witness write',['prep_write_ms']),('Witness validation',['proof_load_ms']),
            ('Prove (CPU + GPU)',['proof_prove_ms']),('Verify + proof write',['proof_verify_ms','proof_write_ms'])]
    values=[sum(sum(float(r.get(k,0)) for k in keys) for r in rows)/len(rows) for _,keys in groups]
    total=statistics.mean(float(r['end_ms'])-float(r['start_ms']) for r in rows)
    groups.append(('IPC + other',[])); values.append(max(0,total-sum(values)))
    bottom=0
    for (name,_),value,color in zip(groups,values,colors):
        if value<=0: continue
        ax.bar(['Serial'],[value],bottom=bottom,label=name,color=color,width=.5)
        if value/total>.07: ax.text(0,bottom+value/2,f'{value:.2f} ms',ha='center',va='center',color='white')
        bottom+=value
    ax.set_title(f"N={d['n']}; backend={d['backend']}\nMean stage time per epoch")
    ax.set_ylabel('Milliseconds'); ax.legend(fontsize=8,loc='upper left',bbox_to_anchor=(0,-.10))
fig.tight_layout()
for ext in ('png','pdf'): fig.savefig(str(prefix)+'-stages.'+ext,dpi=180,bbox_inches='tight')
