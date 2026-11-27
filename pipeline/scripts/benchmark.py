#!/usr/bin/env python3
"""Alternating paired trials, with raw timing artifacts and explicit backend labels."""
import argparse
import json
import os
from pathlib import Path
import shutil
import statistics
import subprocess
import sys

p=argparse.ArgumentParser(description=__doc__)
p.add_argument('inputs',nargs='+')
p.add_argument('--out',required=True,help='new results directory')
p.add_argument('--work',required=True,help='new artifact directory under out/')
p.add_argument('--backend',choices=['cpu','gpu','none'],default='gpu')
p.add_argument('--gpus',default='0')
p.add_argument('--keys')
p.add_argument('--prover',default='out/pipeline_prover_gpu')
p.add_argument('--epochs',type=int,default=12)
p.add_argument('--trials',type=int,default=3)
p.add_argument('--warmup',type=int,default=2)
p.add_argument('--prover-threads',type=int,default=8)
p.add_argument('--queue-depth',type=int,default=4)
p.add_argument('--prep-mode',choices=['serial','overlap'],help='fix preparation mode to isolate scheduling')
a=p.parse_args()
if a.trials<1: p.error('trials must be positive')
busy=subprocess.check_output(['nvidia-smi','--query-compute-apps=pid','--format=csv,noheader'],text=True).strip()
if busy: raise SystemExit('GPU compute processes are active; retry after they finish: '+busy)
out=Path(a.out); out.mkdir(parents=True,exist_ok=False)
work=Path(a.work); work.mkdir(parents=True,exist_ok=False)
subprocess.run(['bash','tools/record_env.sh',str(out/'environment.txt')],check=True)
env_file=out/'environment.txt'
env_file.write_text('\n'.join(line.rstrip() for line in env_file.read_text().splitlines())+'\n')
(out/'command.json').write_text(json.dumps({'argv':sys.argv,'CUDA_VISIBLE_DEVICES':os.getenv('CUDA_VISIBLE_DEVICES')},indent=2))
runs=[]
for trial in range(a.trials):
    for mode in (('serial','pipeline') if trial%2==0 else ('pipeline','serial')):
        name=f'trial-{trial}-{mode}'; dst=work/name
        command=[sys.executable,'pipeline/run.py',*a.inputs,'--out',str(dst),'--backend',a.backend,
                 '--gpus',a.gpus,'--mode',mode,'--epochs',str(a.epochs),'--prover',a.prover,
                 '--prover-threads',str(a.prover_threads),'--queue-depth',str(a.queue_depth),'--warmup',str(a.warmup)]
        if a.keys: command+=['--keys',a.keys]
        if a.prep_mode: command+=['--prep-mode',a.prep_mode]
        subprocess.run(command,check=True,stdout=subprocess.DEVNULL)
        for file in ('summary.json','epochs.csv','trace.json'):
            shutil.copyfile(dst/file,out/f'{name}-{file}')
        r=json.loads((dst/'summary.json').read_text()); r['trial']=trial; runs.append(r)
        print(f"{name}: {r['epochs_per_second']:.4f} epoch/s",flush=True)
serial=[r['epochs_per_second'] for r in runs if r['mode']=='serial']
parallel=[r['epochs_per_second'] for r in runs if r['mode']=='pipeline']
report={'backend':a.backend,'gpu_count':len(a.gpus.split(',')),'n':runs[0]['n'],'epochs_per_trial':a.epochs,
        'trials':a.trials,'serial_epochs_s_median':statistics.median(serial),
        'pipeline_epochs_s_median':statistics.median(parallel),
        'speedup_ratio_of_medians':statistics.median(parallel)/statistics.median(serial),
        'serial_epochs_s_range':[min(serial),max(serial)],'pipeline_epochs_s_range':[min(parallel),max(parallel)],
        'verified_proofs':sum(r['verified_proofs'] for r in runs)}
(out/'comparison.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
