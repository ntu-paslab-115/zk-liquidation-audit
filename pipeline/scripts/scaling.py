#!/usr/bin/env python3
"""Fixed, randomized blocks of real 1/2/4-GPU runs on one allocation."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import random
import statistics
import subprocess
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from run import Runtime, parser as runtime_parser
from paired_benchmark import analyze


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('inputs',nargs='+');p.add_argument('--keys',required=True);p.add_argument('--out',required=True)
    p.add_argument('--counts',default='1,2,4');p.add_argument('--trials',type=int,default=8)
    p.add_argument('--epochs',type=int,default=12);p.add_argument('--total-threads',type=int,default=16)
    p.add_argument('--prover',default='out/pipeline_prover_gpu');p.add_argument('--seed',type=int,default=20261128)
    p.add_argument('--include-dedicated',action='store_true',help='extra 2-GPU, 1-prover, 8-thread historical control')
    a=p.parse_args(); counts=[int(x) for x in a.counts.split(',')]
    if counts!=sorted(set(counts)) or not counts or counts[0]!=1 or any(x not in (1,2,4) for x in counts):
        p.error('counts must be an increasing subset of 1,2,4 starting with 1')
    if not 2<=a.trials<=16 or a.epochs<max(counts) or any(a.total_threads%x for x in counts):
        p.error('require 2..16 trials, epochs >= GPU count, and divisible total threads')
    if a.total_threads>len(os.sched_getaffinity(0)): p.error('total threads exceed available CPU affinity')
    if a.include_dedicated and 2 not in counts: p.error('dedicated control requires count 2')
    visible=os.environ.get('CUDA_VISIBLE_DEVICES')
    device_filter=['--id='+visible] if visible else []
    gpu_info=subprocess.check_output(['nvidia-smi',*device_filter,'--query-gpu=index,uuid,name,driver_version,memory.total','--format=csv,noheader'],text=True)
    available=len(visible.split(',')) if visible else len(gpu_info.strip().splitlines())
    if max(counts)>available: p.error(f'requested {max(counts)} GPUs but only {available} are visible')
    root=Path(a.out).resolve();root.mkdir(parents=True,exist_ok=False)
    configs={f'{n}gpu-shared':dict(gpus=','.join(str(i) for i in range(n)),placement='shared',threads=a.total_threads//n) for n in counts}
    if a.include_dedicated: configs['2gpu-dedicated-8t']=dict(gpus='0,1',placement='dedicated',threads=8)
    rng=random.Random(a.seed);orders=[rng.sample(list(configs),len(configs)) for _ in range(a.trials)]
    protocol={'counts':counts,'trials':a.trials,'epochs':a.epochs,'total_threads':a.total_threads,'seed':a.seed,
              'configs':configs,'orders':orders,'primary_comparison':'2gpu-shared / 1gpu-shared' if 2 in counts else None,
              'criterion':'all trials complete, paired exact two-sided p<.05 and bootstrap lower bound>1.05',
              'stability_check':'descriptive: second-half / first-half geometric-mean throughput within [0.95,1.05]; no claim about future days',
              'scope':'same-node warmed throughput; repeat sessions separately; dedicated control exploratory',
              'job':os.environ.get('SLURM_JOB_ID'),'cuda_visible_devices':visible,'gpu_info':gpu_info,
              'cpu_affinity':sorted(os.sched_getaffinity(0)),
              'binary_sha256':{str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in [Path(a.prover),Path('build/pipeline/prepare_worker')]},
              'backend_sha256':{str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in Path(os.environ.get('ICI_PREFIX','out/icicle-install')).rglob('*.so')},
              'source_sha256':{str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in [Path(__file__),Path('pipeline/run.py'),Path('prover/pipeline/main.go')]},
              'input_sha256':{str(f):hashlib.sha256(Path(f).read_bytes()).hexdigest() for f in a.inputs}}
    (root/'protocol.json').write_text(json.dumps(protocol,indent=2)+'\n')
    runtimes={};blocks=[];telemetry=None
    gpu_log=(root/'gpu-telemetry.csv').open('w')
    try:
        telemetry=subprocess.Popen(['nvidia-smi',*device_filter,'--query-gpu=timestamp,index,utilization.gpu,utilization.memory,memory.used,temperature.gpu,clocks.sm,power.draw','--format=csv','--loop=1'],stdout=gpu_log,stderr=subprocess.DEVNULL)
        for name,cfg in configs.items():
            args=runtime_parser().parse_args([*a.inputs,'--out',str(root/f'{name}-workers'),'--keys',a.keys,
                '--backend','gpu','--prover',a.prover,'--gpus',cfg['gpus'],'--placement',cfg['placement'],
                '--prover-threads',str(cfg['threads']),'--queue-depth',str(2*max(counts)),
                '--prep-mode','overlap','--warmup',str(max(2,max(counts))),'--timeout','45'])
            runtimes[name]=Runtime(args)
        for index,order in enumerate(orders):
            block={'trial':index,'order':order,'runs':{}}
            for name in order:
                block['runs'][name]=runtimes[name].batch(root/f'trial-{index:02d}-{name}',epochs=a.epochs)
                health={}
                for worker in runtimes[name].workers:
                    status=Path(f'/proc/{worker.p.pid}/status').read_text()
                    health[str(worker.p.pid)]={line.split(':')[0]:line.split(':',1)[1].strip() for line in status.splitlines() if line.startswith(('VmRSS:','VmHWM:','Threads:'))}
                (root/f'trial-{index:02d}-{name}'/'worker-health.json').write_text(json.dumps(health,indent=2)+'\n')
            for epoch in range(a.epochs):
                expected=(root/f'trial-{index:02d}-{order[0]}'/f'epoch-{epoch:06d}.bin').read_bytes()
                for name in order[1:]:
                    if (root/f'trial-{index:02d}-{name}'/f'epoch-{epoch:06d}.bin').read_bytes()!=expected:
                        raise RuntimeError('Witness differs between GPU configurations')
            blocks.append(block);(root/'blocks.json').write_text(json.dumps(blocks,indent=2)+'\n')
            print(f'BLOCK {index+1}/{a.trials} complete',flush=True)
        comparisons={}
        for name in configs:
            if name=='1gpu-shared':continue
            pairs=[dict(baseline=b['runs']['1gpu-shared'],optimized=b['runs'][name]) for b in blocks]
            comparisons[name]=analyze(pairs,a.trials,a.seed)
        if a.include_dedicated:
            comparisons['shared-vs-dedicated8']=analyze([dict(baseline=b['runs']['2gpu-dedicated-8t'],optimized=b['runs']['2gpu-shared']) for b in blocks],a.trials,a.seed)
        (root/'statistics.json').write_text(json.dumps(comparisons,indent=2)+'\n')
        stability={}
        for name in configs:
            values=[b['runs'][name]['epochs_per_second'] for b in blocks]
            middle=len(values)//2
            ratio=math.exp(statistics.mean(map(math.log,values[middle:]))-statistics.mean(map(math.log,values[:middle])))
            stability[name]={'second_half_over_first_half':ratio,'coefficient_of_variation':statistics.pstdev(values)/statistics.mean(values),
                             'within_five_percent':.95<=ratio<=1.05,'epochs_per_second':values}
        (root/'stability.json').write_text(json.dumps(stability,indent=2)+'\n')
        print(json.dumps(comparisons,indent=2),flush=True)
    except BaseException as error:
        (root/'statistics.json').unlink(missing_ok=True);(root/'FAILED.txt').write_text(str(error)+'\n');raise
    finally:
        for runtime in reversed(list(runtimes.values())):runtime.close()
        if telemetry is not None:
            telemetry.terminate();telemetry.wait(timeout=10)
        gpu_log.close()

if __name__=='__main__':main()
