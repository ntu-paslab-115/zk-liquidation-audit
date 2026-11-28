#!/usr/bin/env python3
"""Predeclared sequential baseline vs one/two-GPU pipeline, with fixed CPU budget."""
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from run import Runtime, parser as runtime_parser
from cuda_devices import resolve_devices
from paired_benchmark import analyze

CONFIGS = {
    '1gpu-baseline': dict(gpus='0', mode='serial', prep='serial', threads=16, provers_per_gpu=1),
    '1gpu-proposed': dict(gpus='0', mode='pipeline', prep='overlap', threads=4, provers_per_gpu=4),
    '2gpu-proposed': dict(gpus='0,1', mode='pipeline', prep='overlap', threads=4, provers_per_gpu=2),
}
COMPARISONS = {
    'single_pipeline': ('1gpu-baseline', '1gpu-proposed'),
    'gpu_scaling': ('1gpu-proposed', '2gpu-proposed'),
    'full_method': ('1gpu-baseline', '2gpu-proposed'),
}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def summarize(blocks, expected, seed):
    if len(blocks) != expected:
        raise ValueError('Incomplete experiment')
    result = {}
    for name, (baseline, proposed) in COMPARISONS.items():
        result[name] = analyze([dict(baseline=b['runs'][baseline], optimized=b['runs'][proposed])
                                for b in blocks], expected, seed)
        result[name].update(baseline=baseline, proposed=proposed)
    # Three planned comparisons form one family. Keep raw p values and Holm-adjusted p values.
    ordered = sorted(result, key=lambda k: result[k]['exact_paired_permutation_two_sided_p'])
    previous = 0.0
    for rank, name in enumerate(ordered):
        row = result[name]
        previous = min(1.0, max(previous, (len(ordered)-rank)*row['exact_paired_permutation_two_sided_p']))
        row['holm_adjusted_p'] = previous
        row['significant_speedup'] = previous < .05 and row['paired_percentile_bootstrap_95ci'][0] > 1
        row['practical_speedup_over_five_percent'] = previous < .05 and row['paired_percentile_bootstrap_95ci'][0] > 1.05
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('inputs', nargs='+')
    parser.add_argument('--keys', required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--trials', type=int, default=8)
    parser.add_argument('--epochs', type=int, default=12)
    parser.add_argument('--seed', type=int, default=20261128)
    args = parser.parse_args()
    if not 6 <= args.trials <= 16 or args.epochs < 4:
        parser.error('Require 6..16 fixed blocks and at least 4 epochs')
    if len(os.sched_getaffinity(0)) < 16:
        parser.error('Need at least 16 available CPU threads')
    inherited_mask = os.environ.get('CUDA_VISIBLE_DEVICES')
    print(json.dumps({'allocation_preflight': {k: os.environ.get(k) for k in
        ('CUDA_VISIBLE_DEVICES', 'CUDA_DEVICE_ORDER', 'SLURM_JOB_GPUS', 'SLURM_STEP_GPUS', 'ZKLA_SLURM_DEVICE_FILES')}}), flush=True)
    cuda_devices = resolve_devices([0, 1])
    visible = [device['uuid'] for device in cuda_devices]
    os.environ['CUDA_VISIBLE_DEVICES'] = ','.join(visible)
    # UUID lookup in nvidia-smi can fail when an unrelated board has an NVML
    # error. Read valid inventory rows, then use the selected numeric NVML IDs.
    inventory = subprocess.run(['nvidia-smi',
        '--query-gpu=index,uuid,name,driver_version,memory.total', '--format=csv,noheader'],
        capture_output=True, text=True, timeout=10)
    rows = {row[1].strip(): row for row in csv.reader(inventory.stdout.splitlines())
            if len(row) == 5 and row[0].strip().isdigit() and row[1].strip().startswith('GPU-')}
    if not all(device in rows for device in visible):
        raise RuntimeError('NVML cannot identify every CUDA-selected GPU')
    gpu_info = '\n'.join(','.join(rows[device]) for device in visible)+'\n'
    device_args = ['--id=' + ','.join(rows[device][0].strip() for device in visible)]
    busy = subprocess.check_output(['nvidia-smi', *device_args,
        '--query-compute-apps=pid', '--format=csv,noheader'], text=True).strip()
    if busy:
        raise RuntimeError('Selected GPUs have active compute processes; no benchmark started')
    root = args.out.resolve()
    root.mkdir(parents=True, exist_ok=False)
    rng = random.Random(args.seed)
    orders = [rng.sample(list(CONFIGS), len(CONFIGS)) for _ in range(args.trials)]
    source_paths = [Path(__file__), Path('pipeline/run.py'), Path('pipeline/cuda_devices.py'), Path('prover/pipeline/main.go'),
                    Path('pipeline/scripts/paired_benchmark.py'), Path('pipeline/src/prepare.cu'),
                    Path('pipeline/scripts/patch_icicle_lifetimes.py')]
    protocol = {
        'configs': CONFIGS, 'comparisons': COMPARISONS, 'trials': args.trials,
        'epochs': args.epochs, 'seed': args.seed, 'orders': orders, 'total_prover_threads': 16,
        'startup': 'parallel', 'warmup': 4, 'queue_depth': 8,
        'method': 'four concurrent epoch provers share one GPU or distribute evenly across two GPUs; all configurations use bounded device warmup and identical lifetime fixes',
        'criterion': 'all fixed blocks; exact paired two-sided p with Holm adjustment across 3 comparisons < .05; 95% bootstrap lower bound > 1; practical threshold > 1.05',
        'stability': 'descriptive: geometric mean throughput second half / first half within [0.95,1.05]',
        'metric': 'verified epochs / batch wall time; startup and warmup excluded; I/O, validation, fill/drain included',
        'scope': 'same-node comparison; all runtimes resident; no interim significance checks or added blocks',
        'gpu_info': gpu_info, 'cuda_visible_devices': visible, 'cuda_devices': cuda_devices,
        'inherited_cuda_visible_devices': inherited_mask,
        'slurm_job_gpus': os.environ.get('SLURM_JOB_GPUS'), 'slurm_step_gpus': os.environ.get('SLURM_STEP_GPUS'),
        'slurm_device_file_mapping': os.environ.get('ZKLA_SLURM_DEVICE_FILES') == '1',
        'cpu_affinity': sorted(os.sched_getaffinity(0)), 'job': os.environ.get('SLURM_JOB_ID'),
        'hostname': os.uname().nodename,
        'source_sha256': {str(p): sha(p) for p in source_paths},
        'binary_sha256': {str(p): sha(p) for p in [Path('out/pipeline_prover_gpu'), Path('build/pipeline/prepare_worker')]},
        'backend_sha256': {str(p): sha(p) for p in Path(os.environ.get('ICI_PREFIX', 'out/icicle-install')).rglob('*.so')},
        'input_sha256': {str(p): sha(p) for p in args.inputs},
        'key_sha256': {p.name: sha(p) for p in Path(args.keys).iterdir() if p.is_file()},
    }
    (root/'protocol.json').write_text(json.dumps(protocol, indent=2)+'\n')
    runtimes, blocks = {}, []
    telemetry = None
    gpu_log = (root/'gpu-telemetry.csv').open('w')
    try:
        telemetry = subprocess.Popen(['nvidia-smi', *device_args,
            '--query-gpu=timestamp,index,utilization.gpu,utilization.memory,memory.used,temperature.gpu,clocks.sm,power.draw',
            '--format=csv', '--loop=1'], stdout=gpu_log, stderr=subprocess.DEVNULL)
        for name, cfg in CONFIGS.items():
            runtime_args = runtime_parser().parse_args([*args.inputs, '--keys', args.keys,
                '--out', str(root/f'{name}-workers'), '--backend', 'gpu', '--prover', 'out/pipeline_prover_gpu',
                '--gpus', cfg['gpus'], '--placement', 'shared', '--mode', cfg['mode'], '--prep-mode', cfg['prep'],
                '--prover-threads', str(cfg['threads']), '--provers-per-gpu', str(cfg['provers_per_gpu']),
                '--queue-depth', '8', '--startup', 'parallel', '--warmup', '4', '--timeout', '45'])
            runtimes[name] = Runtime(runtime_args)
        for index, order in enumerate(orders):
            block = {'trial': index, 'order': order, 'runs': {}}
            for name in order:
                dest = root/f'trial-{index:02d}-{name}'
                record = runtimes[name].batch(dest, epochs=args.epochs)
                if record['verified_proofs'] != args.epochs:
                    raise RuntimeError('Incomplete proof verification')
                block['runs'][name] = record
                health = {}
                for worker in runtimes[name].workers:
                    status = Path(f'/proc/{worker.p.pid}/status').read_text()
                    health[str(worker.p.pid)] = {line.split(':')[0]: line.split(':', 1)[1].strip()
                        for line in status.splitlines() if line.startswith(('VmRSS:', 'VmHWM:', 'Threads:'))}
                (dest/'worker-health.json').write_text(json.dumps(health, indent=2)+'\n')
            for epoch in range(args.epochs):
                witnesses = [(root/f'trial-{index:02d}-{name}'/f'epoch-{epoch:06d}.bin').read_bytes() for name in order]
                if any(w != witnesses[0] for w in witnesses[1:]):
                    raise RuntimeError('Witness bytes differ across configurations')
            blocks.append(block)
            (root/'blocks.json').write_text(json.dumps(blocks, indent=2)+'\n')
            print(f'BLOCK {index+1}/{args.trials} complete', flush=True)
        stats = summarize(blocks, args.trials, args.seed)
        stability = {}
        for name in CONFIGS:
            values = [b['runs'][name]['epochs_per_second'] for b in blocks]
            mid = len(values)//2
            ratio = math.exp(statistics.mean(map(math.log, values[mid:])) - statistics.mean(map(math.log, values[:mid])))
            stability[name] = {'median_epochs_s': statistics.median(values), 'epochs_per_second': values,
                'second_half_over_first_half': ratio, 'within_five_percent': .95 <= ratio <= 1.05,
                'coefficient_of_variation': statistics.pstdev(values)/statistics.mean(values)}
        (root/'statistics.json').write_text(json.dumps(stats, indent=2)+'\n')
        (root/'stability.json').write_text(json.dumps(stability, indent=2)+'\n')
        print(json.dumps(stats, indent=2), flush=True)
    except BaseException as error:
        (root/'statistics.json').unlink(missing_ok=True)
        (root/'FAILED.txt').write_text(str(error)+'\n')
        raise
    finally:
        for runtime in reversed(list(runtimes.values())):
            runtime.close()
        if telemetry is not None:
            telemetry.terminate()
            telemetry.wait(timeout=10)
        gpu_log.close()


if __name__ == '__main__':
    main()
