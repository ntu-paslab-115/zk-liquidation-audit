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


def set_process_affinity(pid, cpus):
    """Set every Linux thread while workers are idle, including CUDA host threads."""
    tasks = Path(f'/proc/{pid}/task')
    wanted = set(cpus)
    for _ in range(5):
        for task in tasks.iterdir():
            try:
                os.sched_setaffinity(int(task.name), wanted)
            except ProcessLookupError:
                pass
        observed = {}
        for task in tasks.iterdir():
            try:
                observed[task.name] = sorted(os.sched_getaffinity(int(task.name)))
            except ProcessLookupError:
                pass
        if observed and all(set(mask) == wanted for mask in observed.values()):
            return observed
    raise RuntimeError(f'Could not enforce CPU affinity for process {pid}')


def summarize(blocks, expected, seed, comparisons=None):
    if len(blocks) != expected:
        raise ValueError('Incomplete experiment')
    result = {}
    for name, (baseline, proposed) in (COMPARISONS if comparisons is None else comparisons).items():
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
    parser.add_argument('--single-provers', type=int, default=4)
    parser.add_argument('--dual-provers-per-gpu', type=int, default=2)
    parser.add_argument('--gpu-safety', choices=['blocking', 'async'], default='blocking')
    parser.add_argument('--queue-depth', type=int, default=8)
    parser.add_argument('--scaling-only', action='store_true', help='compare the two proposed configurations only')
    parser.add_argument('--timeout', type=float, default=45)
    parser.add_argument('--cuda-wait', choices=['auto', 'sleep'], default='auto')
    parser.add_argument('--cpu-policy', choices=['partitioned', 'shared'], default='partitioned')
    parser.add_argument('--worker-threads', type=int, default=2,
                        help='per-worker Go budget under shared policy; actual CPU affinity remains 16')
    parser.add_argument('--shared-pool', action='store_true',
                        help='reuse subsets of a common resident prover pool to bound VRAM usage')
    parser.add_argument('--system-scaling', action='store_true',
                        help='also measure CPU+GPU scaling, separately from fixed-16-CPU scaling')
    parser.add_argument('--system-cpus', type=int, default=32)
    parser.add_argument('--balanced-cpu-control', action='store_true',
                        help='also measure one GPU with half the system CPU budget')
    parser.add_argument('--system-only', action='store_true',
                        help='single planned comparison: 1 GPU/16 CPUs versus 2 GPUs/system CPUs')
    parser.add_argument('--system-provers-per-gpu', type=int, default=8)
    parser.add_argument('--system-cpu-placement', choices=['shared', 'per-gpu'], default='per-gpu')
    args = parser.parse_args()
    counts = (args.single_provers, 2 * args.dual_provers_per_gpu)
    if any(n < 1 or n > 32 or (args.cpu_policy == 'partitioned' and 16 % n) for n in counts) or args.queue_depth < max(counts):
        parser.error('Worker counts must be in 1..32 and divide 16 when partitioned; queue must cover all workers')
    configs = {name: dict(cfg) for name, cfg in CONFIGS.items()}
    configs['1gpu-proposed'].update(provers_per_gpu=args.single_provers, threads=16 // counts[0])
    configs['2gpu-proposed'].update(provers_per_gpu=args.dual_provers_per_gpu, threads=16 // counts[1])
    inherited_affinity = sorted(os.sched_getaffinity(0))
    if (args.shared_pool or args.system_scaling) and args.cpu_policy != 'shared':
        parser.error('Shared pool / system scaling requires --cpu-policy shared')
    if args.system_scaling and not args.shared_pool:
        parser.error('System scaling requires --shared-pool to bound resident GPU memory')
    if args.system_cpus < 16 or args.system_cpus % 2:
        parser.error('System CPU budget must be even and at least 16')
    if args.balanced_cpu_control and not args.system_scaling:
        parser.error('Balanced CPU control requires --system-scaling')
    if args.system_only and (not args.system_scaling or args.balanced_cpu_control):
        parser.error('System-only requires system scaling without balanced control')
    max_cpus = args.system_cpus if args.system_scaling else 16
    system_name = f'2gpu-proposed-{args.system_cpus}cpu'
    balanced_name = f'1gpu-proposed-{args.system_cpus//2}cpu'
    if args.cpu_policy == 'shared':
        if not 1 <= args.worker_threads <= 16 or len(inherited_affinity) < max_cpus:
            parser.error(f'shared CPU policy requires {max_cpus} CPUs and worker threads in 1..16')
        os.sched_setaffinity(0, inherited_affinity[:max_cpus])
        for name in ('1gpu-proposed', '2gpu-proposed'):
            configs[name]['threads'] = args.worker_threads
    for cfg in configs.values():
        cfg['cpu_budget'] = 16
    comparisons = dict(COMPARISONS)
    if args.scaling_only:
        del configs['1gpu-baseline']
        comparisons = {'gpu_scaling': COMPARISONS['gpu_scaling']}
    if args.system_scaling:
        if not 1 <= args.system_provers_per_gpu <= 16 or args.queue_depth < 2*args.system_provers_per_gpu:
            parser.error('System prover count must be in 1..16, with queue covering all provers')
        configs[system_name] = dict(configs['2gpu-proposed'], cpu_budget=args.system_cpus,
            provers_per_gpu=args.system_provers_per_gpu, cpu_placement=args.system_cpu_placement)
        comparisons['system_scaling'] = ('1gpu-proposed', system_name)
        comparisons['additional_cpu'] = ('2gpu-proposed', system_name)
        if args.balanced_cpu_control:
            configs[balanced_name] = dict(configs['1gpu-proposed'], cpu_budget=args.system_cpus//2)
            comparisons['balanced_system_scaling'] = (balanced_name, system_name)
    pool_per_gpu = max(args.single_provers, args.dual_provers_per_gpu,
                       args.system_provers_per_gpu if args.system_scaling else 0)
    if args.shared_pool:
        configs['1gpu-proposed']['active_prover_indices'] = list(range(args.single_provers))
        dual_indices = list(range(args.dual_provers_per_gpu)) + list(range(pool_per_gpu, pool_per_gpu+args.dual_provers_per_gpu))
        configs['2gpu-proposed']['active_prover_indices'] = dual_indices
        if args.system_scaling:
            w = args.system_provers_per_gpu
            configs[system_name]['active_prover_indices'] = list(range(w)) + list(range(pool_per_gpu, pool_per_gpu+w))
        if args.balanced_cpu_control:
            configs[balanced_name]['active_prover_indices'] = list(range(args.single_provers))
    if args.system_only:
        configs = {name: configs[name] for name in ('1gpu-proposed', system_name)}
        comparisons = {'system_scaling': ('1gpu-proposed', system_name)}
    warmup = max(4, *counts, 2*args.system_provers_per_gpu if args.system_scaling else 0)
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
    orders = [rng.sample(list(configs), len(configs)) for _ in range(args.trials)]
    source_paths = [Path(__file__), Path('pipeline/run.py'), Path('pipeline/cuda_devices.py'), Path('prover/pipeline/main.go'),
                    Path('pipeline/scripts/paired_benchmark.py'), Path('pipeline/src/prepare.cu'),
                    Path('pipeline/scripts/patch_icicle_lifetimes.py')]
    source_paths.extend([Path('prover/pipeline/backend_gpu.go'), Path('prover/pipeline/backend_cpu.go')])
    protocol = {
        'configs': configs, 'comparisons': comparisons, 'trials': args.trials,
        'epochs': args.epochs, 'seed': args.seed, 'orders': orders,
        'total_prover_threads': 16 if args.cpu_policy == 'partitioned' else None,
        'cpu_policy': args.cpu_policy, 'cpu_budget': 16 if not args.system_scaling else None,
        'cpu_budgets': {name: cfg['cpu_budget'] for name, cfg in configs.items()},
        'shared_pool': args.shared_pool, 'pool_provers_per_gpu': pool_per_gpu if args.shared_pool else None,
        'inherited_cpu_affinity': inherited_affinity,
        'startup': 'parallel', 'warmup': warmup, 'queue_depth': args.queue_depth,
        'gpu_safety': args.gpu_safety,
        'cuda_wait': args.cuda_wait,
        'method': 'bounded resident epoch prover pools; fixed-CPU GPU scaling and optional CPU+GPU system scaling reported separately; identical backend and synchronization fixes',
        'criterion': 'all fixed blocks; exact paired two-sided p with Holm adjustment across declared comparisons < .05; 95% bootstrap lower bound > 1; practical threshold > 1.05',
        'near_double_target': 'GPU scaling point estimate >= 1.8, paired CI lower bound > 1; report all fixed blocks without selective exclusion',
        'stability': 'descriptive: geometric mean throughput second half / first half within [0.95,1.05]',
        'metric': 'verified epochs / batch wall time; startup and warmup excluded; I/O, validation, fill/drain included',
        'scope': 'same-node comparison; all runtimes resident; no interim significance checks or added blocks',
        'gpu_info': gpu_info, 'cuda_visible_devices': visible, 'cuda_devices': cuda_devices,
        'inherited_cuda_visible_devices': inherited_mask,
        'slurm_job_gpus': os.environ.get('SLURM_JOB_GPUS'), 'slurm_step_gpus': os.environ.get('SLURM_STEP_GPUS'),
        'slurm_device_file_mapping': os.environ.get('ZKLA_SLURM_DEVICE_FILES') == '1',
        'cpu_affinity': sorted(os.sched_getaffinity(0)), 'job': os.environ.get('SLURM_JOB_ID'),
        'hostname': os.uname().nodename,
        'cpu_topology': subprocess.check_output(['lscpu', '-e=CPU,CORE,SOCKET,NODE'], text=True),
        'source_sha256': {str(p): sha(p) for p in source_paths},
        'binary_sha256': {str(p): sha(p) for p in [Path('out/pipeline_prover_gpu'), Path('build/pipeline/prepare_worker')]},
        'backend_sha256': {str(p): sha(p) for p in Path(os.environ.get('ICI_PREFIX', 'out/icicle-install')).rglob('*.so')},
        'input_sha256': {str(p): sha(p) for p in args.inputs},
        'key_sha256': {p.name: sha(p) for p in Path(args.keys).iterdir() if p.is_file()},
    }
    (root/'protocol.json').write_text(json.dumps(protocol, indent=2)+'\n')
    runtimes, blocks, owned = {}, [], []
    telemetry = None
    gpu_log = (root/'gpu-telemetry.csv').open('w')
    try:
        telemetry = subprocess.Popen(['nvidia-smi', *device_args,
            '--query-gpu=timestamp,index,utilization.gpu,utilization.memory,memory.used,temperature.gpu,clocks.sm,power.draw',
            '--format=csv', '--loop=1'], stdout=gpu_log, stderr=subprocess.DEVNULL)
        pool_runtime = None
        for name, cfg in configs.items():
            if args.shared_pool and name != '1gpu-baseline' and pool_runtime is not None:
                runtimes[name] = pool_runtime
                continue
            runtime_cfg = dict(cfg)
            if args.shared_pool and name != '1gpu-baseline':
                runtime_cfg.update(gpus='0,1', provers_per_gpu=pool_per_gpu)
            runtime_args = runtime_parser().parse_args([*args.inputs, '--keys', args.keys,
                '--out', str(root/f'{name}-workers'), '--backend', 'gpu', '--prover', 'out/pipeline_prover_gpu',
                '--gpus', runtime_cfg['gpus'], '--placement', 'shared', '--mode', cfg['mode'], '--prep-mode', cfg['prep'],
                '--prover-threads', str(cfg['threads']), '--provers-per-gpu', str(runtime_cfg['provers_per_gpu']),
                '--queue-depth', str(args.queue_depth), '--startup', 'parallel', '--warmup', str(warmup),
                '--gpu-safety', args.gpu_safety, '--timeout', str(args.timeout), '--cuda-wait', args.cuda_wait])
            runtimes[name] = Runtime(runtime_args)
            owned.append(runtimes[name])
            if args.shared_pool and name != '1gpu-baseline':
                pool_runtime = runtimes[name]
        for index, order in enumerate(orders):
            block = {'trial': index, 'order': order, 'runs': {}}
            for name in order:
                dest = root/f'trial-{index:02d}-{name}'
                affinity = {}
                expected_affinity = {}
                if args.cpu_policy == 'shared':
                    cpus = inherited_affinity[:configs[name]['cpu_budget']]
                    # Idle configurations retain keys but perform no proofs. Apply
                    # the cap to every resident worker and the preparation/scheduler.
                    groups = [(os.getpid(), None), (telemetry.pid, None)]
                    for rt in owned:
                        groups.append((rt.prep.p.pid, None))
                        groups.extend((w.p.pid, d) for w,d in zip(rt.provers, rt.prover_devices))
                    for pid, device in groups:
                        mask = cpus
                        if configs[name].get('cpu_placement') == 'per-gpu':
                            gpu = visible.index(device) if device else 0
                            per_gpu = len(cpus)//2
                            mask = cpus[gpu*per_gpu:(gpu+1)*per_gpu]
                        expected_affinity[str(pid)] = mask
                        affinity[str(pid)] = set_process_affinity(pid, mask)
                record = runtimes[name].batch(dest, epochs=args.epochs,
                    prover_indices=configs[name].get('active_prover_indices'))
                (dest/'cpu-affinity.json').write_text(json.dumps(affinity, indent=2)+'\n')
                (dest/'cpu-affinity-policy.json').write_text(json.dumps(expected_affinity, indent=2)+'\n')
                for pid, mask in expected_affinity.items():
                    for task in Path(f'/proc/{pid}/task').iterdir():
                        try:
                            actual = sorted(os.sched_getaffinity(int(task.name)))
                        except ProcessLookupError:
                            continue
                        if actual != mask:
                            raise RuntimeError(f'CPU affinity changed during batch: {pid}/{task.name}')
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
        stats = summarize(blocks, args.trials, args.seed, comparisons)
        stability = {}
        for name in configs:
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
        for runtime in reversed(owned):
            runtime.close()
        if telemetry is not None:
            telemetry.terminate()
            telemetry.wait(timeout=10)
        gpu_log.close()


if __name__ == '__main__':
    main()
