#!/usr/bin/env python3
"""Predeclared paired comparison with resident workers and equal total prover threads."""
import argparse
import hashlib
import itertools
import json
import math
import os
from pathlib import Path
import random
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import Runtime, parser as runtime_parser


def analyze(pairs, expected, seed=20261127):
    if len(pairs) != expected:
        raise ValueError('Incomplete experiment: do not infer success from a partial run')
    logs = [math.log(p['optimized']['epochs_per_second']/p['baseline']['epochs_per_second']) for p in pairs]
    observed = statistics.mean(logs)
    # Exact paired sample-exchange test on the mean log speedup (all 2**n assignments).
    null = [statistics.mean(x*s for x,s in zip(logs,signs))
            for signs in itertools.product((-1,1),repeat=len(logs))]
    pvalue = sum(abs(x) >= abs(observed)-1e-12 for x in null)/len(null)
    rng = random.Random(seed)
    boot = sorted(statistics.mean(rng.choices(logs,k=len(logs))) for _ in range(50000))
    def quantile(q):
        pos = (len(boot)-1)*q
        lo = int(pos); fraction = pos-lo
        return boot[lo]*(1-fraction)+boot[min(lo+1,len(boot)-1)]*fraction
    ci = [math.exp(quantile(.025)),math.exp(quantile(.975))]
    return {'pairs':len(pairs),'geometric_mean_speedup':math.exp(observed),
            'paired_percentile_bootstrap_95ci':ci,'bootstrap_resamples':50000,
            'exact_paired_permutation_two_sided_p':pvalue,
            'per_pair_speedups':[math.exp(x) for x in logs],
            'baseline_epochs_s_median':statistics.median(p['baseline']['epochs_per_second'] for p in pairs),
            'optimized_epochs_s_median':statistics.median(p['optimized']['epochs_per_second'] for p in pairs),
            'meets_predeclared_criterion':pvalue<.05 and ci[0]>1.05,
            'verified_proofs':sum(p[c]['verified_proofs'] for p in pairs for c in ('baseline','optimized'))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs',nargs='+')
    parser.add_argument('--out',required=True)
    parser.add_argument('--keys',required=True)
    parser.add_argument('--gpus',default='0,1')
    parser.add_argument('--pairs',type=int,default=10)
    parser.add_argument('--epochs',type=int,default=12)
    parser.add_argument('--threads',type=int,default=16)
    parser.add_argument('--seed',type=int,default=20261127)
    parser.add_argument('--timeout',type=float,default=30)
    parser.add_argument('--backend',choices=['cpu','gpu'],default='gpu')
    parser.add_argument('--prover',default='out/pipeline_prover_gpu')
    args=parser.parse_args()
    gpu_count=len(args.gpus.split(','))
    if not 2<=args.pairs<=16 or args.epochs<1 or args.threads<gpu_count or args.threads%gpu_count:
        parser.error('Require 2..16 pairs, positive epochs, and threads divisible by GPU count')
    if args.backend=='gpu' and gpu_count!=2:
        parser.error('This controlled GPU comparison is designed for exactly two GPUs')
    result=Path(args.out).resolve();result.mkdir(parents=True,exist_ok=False)
    rng=random.Random(args.seed)
    orders=[['baseline','optimized'] if rng.getrandbits(1) else ['optimized','baseline'] for _ in range(args.pairs)]
    protocol={'pairs':args.pairs,'epochs_per_batch':args.epochs,'orders':orders,'seed':args.seed,
              'total_prover_threads':args.threads,'backend':args.backend,'gpus':args.gpus,
              'baseline':{'placement':'dedicated','prover_workers':1,'threads_per_prover':args.threads},
              'optimized':{'placement':'shared','prover_workers':gpu_count,'threads_per_prover':args.threads//gpu_count},
              'fixed_for_both':'overlap preparation, pipeline mode, queue depth 4, same keys/inputs, blocking ICICLE',
              'success_criterion':'all pairs complete; two-sided exact paired p<0.05 AND paired bootstrap 95% lower bound>1.05',
              'experimental_unit':'whole batch; individual epochs are not independent replicates',
              'source_sha256':hashlib.sha256((Path(__file__).parents[1]/'run.py').read_bytes()).hexdigest(),
              'input_sha256':{str(p):hashlib.sha256(Path(p).read_bytes()).hexdigest() for p in args.inputs},
              'job_id':os.environ.get('SLURM_JOB_ID')}
    (result/'protocol.json').write_text(json.dumps(protocol,indent=2)+'\n')
    runtimes={};pairs=[];started=time.perf_counter()
    try:
        for name,placement,threads in [('baseline','dedicated',args.threads),('optimized','shared',args.threads//gpu_count)]:
            cfg=runtime_parser().parse_args([*args.inputs,'--out',str(result/f'{name}-workers'),
                '--keys',args.keys,'--gpus',args.gpus,'--backend',args.backend,'--prover',args.prover,
                '--placement',placement,'--prover-threads',str(threads),'--queue-depth','4',
                '--mode','pipeline','--prep-mode','overlap','--warmup','2','--timeout',str(args.timeout)])
            runtimes[name]=Runtime(cfg)
        (result/'startup.json').write_text(json.dumps({name:r.setup_ms for name,r in runtimes.items()},indent=2)+'\n')
        # Each pair uses exactly the same snapshots, in the same order, including fresh I/O.
        for index,order in enumerate(orders):
            pair={'pair':index,'order':order}
            for name in order:
                pair[name]=runtimes[name].batch(result/f'pair-{index:02d}-{name}',epochs=args.epochs)
            for epoch in range(args.epochs):
                paths=[result/f'pair-{index:02d}-{name}'/f'epoch-{epoch:06d}.bin' for name in order]
                if paths[0].read_bytes()!=paths[1].read_bytes():
                    raise RuntimeError('witness bytes differ between configurations')
            pairs.append(pair)
            (result/'pairs.json').write_text(json.dumps(pairs,indent=2)+'\n')
            print(f"PAIR {index+1}/{args.pairs}: {pair['optimized']['epochs_per_second']/pair['baseline']['epochs_per_second']:.4f}x",flush=True)
        summary=analyze(pairs,args.pairs,args.seed)
        summary['wall_seconds_including_startup']=time.perf_counter()-started
        (result/'statistics.json').write_text(json.dumps(summary,indent=2)+'\n')
        print(json.dumps(summary,indent=2),flush=True)
    except BaseException as error:
        (result/'statistics.json').unlink(missing_ok=True)
        (result/'FAILED.txt').write_text(str(error)+'\n')
        raise
    finally:
        for runtime in reversed(list(runtimes.values())):
            runtime.close()

if __name__=='__main__':
    main()
