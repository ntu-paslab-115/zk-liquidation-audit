#!/usr/bin/env python3
"""Export actual CUPTI kernel intervals and quantify Merkle/witness overlap."""
import argparse,csv,json,sqlite3
from pathlib import Path
p=argparse.ArgumentParser(description=__doc__);p.add_argument('sqlite');p.add_argument('--out',type=Path,required=True)
a=p.parse_args();a.out.mkdir(exist_ok=True,parents=True)
c=sqlite3.connect(f'file:{a.sqlite}?mode=ro',uri=True)
rows=c.execute('SELECT k.start,k.end,k.deviceId,k.contextId,k.streamId,s.value FROM CUPTI_ACTIVITY_KIND_KERNEL k JOIN StringIds s ON k.shortName=s.id ORDER BY k.start').fetchall()
if not rows:raise SystemExit('No CUDA kernels captured')
with (a.out/'cuda-kernels.csv').open('w') as f:
    writer=csv.writer(f,lineterminator='\n');writer.writerow(['start_ns','end_ns','device','context','stream','kernel']);writer.writerows(rows)
merkle=[r for r in rows if r[5].startswith('k_subtree') or 'merkle' in r[5].lower()]
witness=[r for r in rows if r[5]=='staged_kernel']
intersections=[max(0,min(m[1],w[1])-max(m[0],w[0])) for m in merkle for w in witness if m[2:4]==w[2:4] and m[4]!=w[4]]
summary={'kernel_count':len(rows),'merkle_kernels':len(merkle),'witness_kernels':len(witness),
         'different_stream_overlap_us':sum(intersections)/1000,'overlapping_pairs':sum(x>0 for x in intersections),
         'witness_total_us':sum(w[1]-w[0] for w in witness)/1000,
         'scope':'actual GPU kernel intervals, preparation only; profiling overhead included; not a throughput benchmark'}
(a.out/'cuda-overlap.json').write_text(json.dumps(summary,indent=2)+'\n');print(json.dumps(summary,indent=2))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
groups=[];previous=-1
for end in [r[1] for r in rows if r[5]=='patch_root']:
    groups.append([r for r in rows if previous < r[0] <= end]);previous=end
colors={'k_subtree':'#177b85','staged_kernel':'#b66231','patch_root':'#697d99'}
fig,axes=plt.subplots(len(groups),1,figsize=(9,2.1*len(groups)),squeeze=False)
for index,shown in enumerate(groups):
    ax=axes[index,0];start=shown[0][0];streams=sorted(set(r[4] for r in shown))
    for r in shown:
        lane=streams.index(r[4]);ax.broken_barh([((r[0]-start)/1e6,(r[1]-r[0])/1e6)],(lane-.3,.6),facecolors=colors.get(r[5],'gray'))
    ax.set_yticks(range(len(streams)),[f'Stream {s}' for s in streams])
    ax.set_title(f'Epoch {index+1}');ax.set_xlabel('GPU time from first kernel of epoch (ms)')
from matplotlib.patches import Patch
fig.legend(handles=[Patch(color=color,label=name) for name,color in colors.items()],loc='upper center',ncol=3,bbox_to_anchor=(.5,.96))
fig.suptitle('Nsight CUPTI: all captured epochs, actual kernel intervals')
fig.tight_layout(rect=[0,0,1,.92]);fig.savefig(a.out/'cuda-timeline.png',dpi=180)
