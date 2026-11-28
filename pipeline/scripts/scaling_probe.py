#!/usr/bin/env python3
"""Fixed-size exploratory scheduling sweep; not confirmatory inference."""
import argparse, hashlib, json, os, statistics, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import Runtime, parser as runtime_parser
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('inputs',nargs='+');p.add_argument('--keys',required=True)
p.add_argument('--out',type=Path,required=True);p.add_argument('--variants',required=True,
    help='comma-separated GPUcount:workersPerGPU:threads:asyncOrBlocking')
p.add_argument('--epochs',type=int,default=32);p.add_argument('--trials',type=int,default=3)
p.add_argument('--timeout',type=float,default=45)
p.add_argument('--cuda-wait',choices=['auto','sleep'],default='auto')
p.add_argument('--cpu-policy',choices=['partitioned','shared'],default='partitioned')
p.add_argument('--cpu-budget',type=int,default=16)
p.add_argument('--cpu-per-gpu',action='store_true')
a=p.parse_args()
if min(a.epochs,a.trials,a.timeout)<=0:p.error('epochs, trials and timeout must be positive')
if a.cpu_per_gpu and a.cpu_policy!='shared':p.error('per-GPU CPU sets require shared CPU policy')
if a.cpu_policy=='shared':
 available=sorted(os.sched_getaffinity(0))
 if a.cpu_budget<1 or len(available)<a.cpu_budget:p.error('CPU budget exceeds available CPUs')
 os.sched_setaffinity(0,available[:a.cpu_budget])
variants=[]
for v in a.variants.split(','):
 g,w,t,s=v.split(':');g,w,t=int(g),int(w),int(t)
 if g not in [1,2] or w<1 or w>16 or t<1 or t>16 or (a.cpu_policy=='partitioned' and g*w*t!=16) or s not in ['blocking','async']:p.error('Invalid workers or CPU policy')
 variants.append((v,g,w,t,s))
a.out.mkdir(parents=True,exist_ok=False)
protocol={'purpose':'exploratory; fixed batches, no significance testing','variants':variants,'epochs':a.epochs,'trials':a.trials,'cuda_wait':a.cuda_wait,
 'cpu_policy':a.cpu_policy,'cpu_affinity':sorted(os.sched_getaffinity(0)),'cpu_budget':a.cpu_budget,'cpu_per_gpu':a.cpu_per_gpu,
 'source_sha256':{str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in [Path('pipeline/run.py'),Path('pipeline/scripts/patch_icicle_lifetimes.py'),Path(__file__)]},
 'binary_sha256':hashlib.sha256(Path('out/pipeline_prover_gpu').read_bytes()).hexdigest()}
(a.out/'protocol.json').write_text(json.dumps(protocol,indent=2)+'\n')
report={}
try:
 for v,g,w,t,s in variants:
  name=v.replace(':','-')
  args=runtime_parser().parse_args([*a.inputs,'--keys',a.keys,'--out',str(a.out/(name+'-workers')),
    '--backend','gpu','--prover','out/pipeline_prover_gpu','--gpus',','.join(map(str,range(g))),
    '--provers-per-gpu',str(w),'--prover-threads',str(t),'--gpu-safety',s,'--warmup',str(max(4,g*w)),
    '--queue-depth',str(max(8,2*g*w)),'--timeout',str(a.timeout),'--cuda-wait',a.cuda_wait])
  runtime=Runtime(args)
  try:
   if a.cpu_per_gpu:
    from three_way import set_process_affinity
    cpus=sorted(os.sched_getaffinity(0))
    if len(cpus)%g:p.error('CPU set must divide across GPUs')
    for i,worker in enumerate(runtime.provers):
     device=i//w
     set_process_affinity(worker.p.pid,cpus[device*len(cpus)//g:(device+1)*len(cpus)//g])
   rows=[runtime.batch(a.out/(name+f'-trial-{i:02d}'),epochs=a.epochs) for i in range(a.trials)]
  finally:runtime.close()
  report[v]={'runs':rows,'median_epochs_s':statistics.median(r['epochs_per_second'] for r in rows)}
  (a.out/'probe.json').write_text(json.dumps(report,indent=2)+'\n')
  print('PROBE',v,report[v]['median_epochs_s'],flush=True)
except BaseException as e:
 (a.out/'FAILED.txt').write_text(str(e)+'\n');raise
