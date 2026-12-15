#!/usr/bin/env python3
"""One H100, fixed 16 CPU affinity, paired N=1024 batches and a separate tracing pass."""
import argparse
import csv
import ctypes
import hashlib
import json
import os
from pathlib import Path
import random
import subprocess
import sys
from contextlib import ExitStack, redirect_stdout

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cuda_devices import resolve_devices
from run import Runtime, parser

SEED, BLOCKS, EPOCHS = 20261129, 8, 48
INPUTS = sorted(Path('out/epochs-1024').glob('*.json'))
KEYS = Path('out/keys-1024')
# The primary sweep keeps k * threads = 16. The second sweep fixes the
# per-process thread limit, including the single-prover solver control.
CONFIGS = {
    'a': ('serial', 'serial', 1, 16),
    'b': ('pipeline', 'overlap', 1, 16),
    **{f'c{k}': ('phased', 'serial', k, 16 // k) for k in (1, 2, 4, 8)},
    'd': ('pipeline', 'overlap', 8, 2),
    **{f'c{k}-t2': ('phased', 'serial', k, 2) for k in (1, 2, 4)},
    'c8-streams': ('phased', 'overlap', 8, 2),
}


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n')


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def preflight(root, profile):
    cpus = sorted(os.sched_getaffinity(0))[:16]
    if len(cpus) != 16 or len(INPUTS) != 4 or (KEYS / 'n.txt').read_text().strip() != '1024':
        raise RuntimeError('Need 16 CPUs, four snapshots and N=1024 keys')
    os.sched_setaffinity(0, cpus)
    device, = resolve_devices([0])
    if 'H100' not in device['name']:
        raise RuntimeError(device)
    os.environ['CUDA_VISIBLE_DEVICES'] = device['uuid']
    rng = random.Random(SEED)
    orders = [rng.sample(list(CONFIGS), len(CONFIGS)) for _ in range(BLOCKS)]
    if profile:
        orders = [['a', 'c1-t2', 'd']]
    sources = [Path(p) for p in (
        'pipeline/run.py', 'pipeline/cuda_devices.py', 'pipeline/prover/main.go',
        'pipeline/src/prepare.cu', 'pipeline/scripts/ablation.py', 'pipeline/scripts/build_ablation.sh',
        'pipeline/scripts/nano5_ablation.sbatch', 'pipeline/scripts/patch_icicle_lifetimes.py',
        'out/gnark-overlay/measure.go', 'out/gnark-overlay/main.go', 'out/gnark-overlay/device.go',
        'build/pipeline/prepare_worker', 'out/ablation_gpu', 'out/ablation_cpu')]
    sources.extend(Path('out/icicle-install').rglob('*.so'))
    protocol = dict(job=os.environ.get('SLURM_JOB_ID'), host=os.uname().nodename,
                    n=1024, cpus=cpus, device=device, profile=profile, seed=SEED, orders=orders,
                    epochs=EPOCHS if not profile else 16, warmup_per_pool=24 if not profile else 8,
                    configs={n: dict(mode=m, prep=p, k=k, threads=t)
                             for n, (m, p, k, t) in CONFIGS.items()},
                    source_and_binary_sha256={str(p): sha(p) for p in sources},
                    inputs_sha256={str(p): sha(p) for p in INPUTS},
                    keys_sha256={p.name: sha(p) for p in KEYS.iterdir() if p.is_file()})
    save(root / 'protocol.json', protocol)
    return protocol


def start_pool(root, threads, protocol):
    count = 16 // threads
    args = parser().parse_args([
        *map(str, INPUTS), '--keys', str(KEYS), '--out', str(root / f'pool-t{threads}'),
        '--backend', 'gpu', '--prover', 'out/ablation_gpu', '--prover-threads', str(threads),
        '--provers-per-gpu', str(count), '--warmup', str(protocol['warmup_per_pool']),
        '--queue-depth', str(EPOCHS), '--gpu-safety', 'async', '--cuda-wait', 'sleep',
        '--prep-mode', 'overlap' if threads == 2 else 'serial', '--timeout', '240'])
    print(f'Starting {count} workers x {threads} threads', flush=True)
    return Runtime(args)


def stop_pool(rt):
    # EOF lets CUDA tracing flush its last buffers on normal process exit.
    for w in rt.workers:
        w.p.stdin.close()
    for w in rt.workers:
        try:
            w.p.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pass
    rt.close()


def run(root, profile):
    root.mkdir(parents=True, exist_ok=False)
    protocol = preflight(root, profile)
    nvtx = ctypes.CDLL('libnvToolsExt.so.1') if profile else None
    with ExitStack() as stack:
        pools = {}
        for t in ([16, 2] if profile else [16, 8, 4, 2]):
            rt = start_pool(root, t, protocol)
            stack.callback(stop_pool, rt)
            pools[t] = rt
            if rt.n != 1024 or any(w.ready['solver_tasks'] != t or w.ready['gomaxprocs'] != t
                                   for w in rt.provers):
                raise RuntimeError('Wrong circuit or solver configuration')
        save(root / 'workers.json', {
            t: dict(prep=rt.prep.p.pid, provers=[w.p.pid for w in rt.provers],
                    startup_ms=rt.setup_ms) for t, rt in pools.items()})
        # Reuse one resident worker of each preparation type across every case.
        preps = {rt.prep_mode: rt.prep for rt in pools.values()}
        blocks = []
        for i, order in enumerate(protocol['orders']):
            runs = {}
            for name in order:
                mode, prep, k, t = CONFIGS[name]
                rt = pools[t]
                rt.prep, rt.prep_mode = preps[prep], prep
                dest = root / f'trial-{i:02d}-{name}'
                if nvtx:
                    nvtx.nvtxRangePushA(name.encode())
                with (root / 'batches.log').open('a') as log, redirect_stdout(log):
                    result = rt.batch(dest, mode=mode, epochs=protocol['epochs'], prover_indices=range(k))
                if nvtx:
                    nvtx.nvtxRangePop()
                with (dest / 'epochs.csv').open() as f:
                    rows = list(csv.DictReader(f))
                if (result['verified_proofs'] != protocol['epochs'] or
                        {int(r['prover_worker']) for r in rows} != set(range(k)) or
                        not all(0 < float(r['proof_solve_ms']) <= float(r['proof_prove_ms']) for r in rows)):
                    raise RuntimeError(f'Incomplete measurements in {dest}')
                if mode == 'phased' and max(float(r['prepared_ms']) for r in rows) > min(
                        float(r['prove_start_ms']) for r in rows):
                    raise RuntimeError('Preparation crossed phase boundary')
                runs[name] = result
                print(f"block {i+1} {name} {result['epochs_per_second']:.3f} epochs/s", flush=True)
            blocks.append(runs)
            save(root / 'blocks.json', blocks)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('out', type=Path)
    cli.add_argument('--profile', action='store_true')
    args = cli.parse_args()
    run(args.out, args.profile)
