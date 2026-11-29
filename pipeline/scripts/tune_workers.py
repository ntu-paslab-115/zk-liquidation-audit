#!/usr/bin/env python3
"""Exploratory workers-per-GPU tuning; use fresh held-out runs for final claims."""
import argparse
import hashlib
import json
from pathlib import Path
import random
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import Runtime, parser as runtime_parser

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('inputs', nargs='+')
parser.add_argument('--keys', required=True)
parser.add_argument('--out', type=Path, required=True)
parser.add_argument('--counts', default='1,2,4')
parser.add_argument('--gpus', default='0')
parser.add_argument('--trials', type=int, default=3)
parser.add_argument('--epochs', type=int, default=12)
args = parser.parse_args()
counts = [int(v) for v in args.counts.split(',')]
gpu_count = len(args.gpus.split(','))
if any(n < 1 or 16 % (n*gpu_count) for n in counts):
    parser.error('worker counts must divide the fixed total of 16 CPU threads')
args.out.mkdir(parents=True, exist_ok=False)
rng = random.Random(2026112801)
orders = [rng.sample(counts, len(counts)) for _ in range(args.trials)]
(args.out/'protocol.json').write_text(json.dumps({'orders': orders, 'epochs': args.epochs,
    'gpus': args.gpus, 'total_prover_threads': 16, 'queue_depth': 8, 'purpose': 'exploratory tuning only; fresh processes per run',
    'source_sha256': {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in
        [Path('pipeline/run.py'), Path('pipeline/cuda_devices.py'), Path(__file__)]}}, indent=2)+'\n')
blocks = []
try:
    for index, order in enumerate(orders):
        block = {'trial': index, 'order': order, 'runs': {}}
        for workers in order:
            dest = args.out/f'trial-{index:02d}-{workers}workers'
            cfg = runtime_parser().parse_args([*args.inputs, '--keys', args.keys, '--out', str(args.out/f'workers-{index:02d}-{workers}'),
                '--backend', 'gpu', '--prover', 'out/pipeline_prover_gpu', '--gpus', args.gpus,
                '--provers-per-gpu', str(workers), '--prover-threads', str(16//(workers*gpu_count)),
                '--mode', 'pipeline', '--prep-mode', 'overlap', '--queue-depth', '8', '--warmup', '4'])
            runtime = Runtime(cfg)
            try:
                block['runs'][str(workers)] = runtime.batch(dest, epochs=args.epochs)
            finally:
                runtime.close()
        for epoch in range(args.epochs):
            blobs = [(args.out/f'trial-{index:02d}-{w}workers'/f'epoch-{epoch:06d}.bin').read_bytes() for w in order]
            assert all(b == blobs[0] for b in blobs)
        blocks.append(block)
        (args.out/'blocks.json').write_text(json.dumps(blocks, indent=2)+'\n')
        print(f'TUNING BLOCK {index+1}/{args.trials} complete', flush=True)
    report = {str(w): {'median_epochs_s': statistics.median(b['runs'][str(w)]['epochs_per_second'] for b in blocks),
                        'values': [b['runs'][str(w)]['epochs_per_second'] for b in blocks]} for w in counts}
    (args.out/'tuning.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2), flush=True)
except BaseException as error:
    (args.out/'FAILED.txt').write_text(str(error)+'\n')
    raise
