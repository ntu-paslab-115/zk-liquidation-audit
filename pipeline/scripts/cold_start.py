#!/usr/bin/env python3
"""Cold-start ablation: identical workers, serial vs concurrent loading/warmup."""
import argparse,json,random,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from run import Runtime,parser as runtime_parser
from paired_benchmark import analyze
p=argparse.ArgumentParser(description=__doc__)
p.add_argument('inputs',nargs='+');p.add_argument('--keys',required=True);p.add_argument('--out',type=Path,required=True)
p.add_argument('--gpus',default='0,1');p.add_argument('--trials',type=int,default=6);p.add_argument('--epochs',type=int,default=12)
p.add_argument('--prover-threads',type=int,default=8);p.add_argument('--seed',type=int,default=20261129)
a=p.parse_args()
if not 2<=a.trials<=16 or a.epochs<1:p.error('require 2..16 pairs and positive epochs')
a.out.mkdir(parents=True,exist_ok=False)
rng=random.Random(a.seed);orders=[rng.sample(['serial','parallel'],2) for _ in range(a.trials)]
(a.out/'protocol.json').write_text(json.dumps({'orders':orders,'gpus':a.gpus,'trials':a.trials,'epochs':a.epochs,
    'prover_threads':a.prover_threads,'metric':'epochs / (startup + warmup + batch), key generation excluded',
    'filesystem_cache':'not flushed; random order; cold means fresh processes, not cold disk cache'},indent=2)+'\n')
pairs=[]
try:
    for index,order in enumerate(orders):
        pair={'pair':index,'order':order}
        for strategy in order:
            dest=a.out/f'trial-{index:02d}-{strategy}'
            cfg=runtime_parser().parse_args([*a.inputs,'--keys',a.keys,'--out',str(dest/'workers'),
                '--backend','gpu','--prover','out/pipeline_prover_gpu','--gpus',a.gpus,'--placement','shared',
                '--startup',strategy,'--prover-threads',str(a.prover_threads),'--queue-depth',str(2*len(a.gpus.split(',')))])
            runtime=Runtime(cfg)
            try:
                summary=runtime.batch(dest/'batch',epochs=a.epochs)
                record=dict(summary)
                record['warm_epochs_per_second']=record['epochs_per_second']
                record['cold_elapsed_ms']=runtime.setup_ms+summary['elapsed_ms']
                record['epochs_per_second']=a.epochs*1000/record['cold_elapsed_ms']
                pair['baseline' if strategy=='serial' else 'optimized']=record
            finally:runtime.close()
        for epoch in range(a.epochs):
            left=a.out/f'trial-{index:02d}-serial/batch/epoch-{epoch:06d}.bin'
            right=a.out/f'trial-{index:02d}-parallel/batch/epoch-{epoch:06d}.bin'
            if left.read_bytes()!=right.read_bytes():raise RuntimeError('Witness bytes differ')
        pairs.append(pair);(a.out/'pairs.json').write_text(json.dumps(pairs,indent=2)+'\n')
        print(f'Cold pair {index+1}/{a.trials} completed',flush=True)
    (a.out/'statistics.json').write_text(json.dumps(analyze(pairs,a.trials,a.seed),indent=2)+'\n')
except BaseException as error:
    (a.out/'statistics.json').unlink(missing_ok=True);(a.out/'FAILED.txt').write_text(str(error)+'\n');raise
