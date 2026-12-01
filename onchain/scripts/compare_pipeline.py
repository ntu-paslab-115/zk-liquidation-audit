"""Paired same-pool comparison, invoked by run_real_epoch.py --compare.

Both cases run member 4's identical Runtime.batch. The integrated case also
converts and submits its own newly generated proofs to the same local Anvil.
"""
import hashlib
import csv
import io
import json
import os
import pwd
from pathlib import Path
import random
import shutil
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]


def dump(path, value):
    Path(path).write_text(json.dumps(value, indent=2)+'\n')


def selected_processes(text, devices):
    """Parse exact UUID matches; unrelated boards do not block this run."""
    selected = {d['uuid']: d['ordinal'] for d in devices}
    result = []
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 4 or row[0].strip() not in selected:
            continue
        uuid, pid, name, memory = [s.strip() for s in row[:4]]
        if not pid.isdigit():
            raise RuntimeError(f'cannot identify process on selected GPU: {row}')
        item = dict(gpu=selected[uuid], uuid=uuid, pid=int(pid), process=name, memory=memory)
        proc = Path('/proc')/pid
        try:
            item['user'] = pwd.getpwuid(proc.stat().st_uid).pw_name
            status = dict(line.split(':', 1) for line in (proc/'status').read_text().splitlines() if ':' in line)
            item['ppid'] = int(status['PPid'].strip())
            item['process_visible'] = True
        except (OSError, KeyError):
            # Missing /proc entries can mean a different PID namespace; never
            # assume that an NVML process is harmless just because it is hidden.
            item['user'] = 'unknown'
            item['process_visible'] = False
        result.append(item)
    return result


def check_idle(devices, output, *, wait=False, interval=1.0):
    busy = []
    # resolve_devices runs a short-lived CUDA child. Give NVML up to one second
    # to clear its record; persistent jobs still block the comparison.
    attempt = 0
    previous = None
    started = time.monotonic()
    while True:
        query = subprocess.check_output([
            'nvidia-smi', '--query-compute-apps=gpu_uuid,pid,process_name,used_gpu_memory',
            '--format=csv,noheader'], text=True)
        busy = selected_processes(query, devices)
        if not busy:
            dump(output/'gpu-idle-preflight.json', dict(idle=True, devices=devices))
            if wait:
                dump(output/'gpu-wait.json', dict(state='ready', pid=os.getpid(),
                                                  waited_seconds=time.monotonic()-started))
                print('[queue] Both selected GPUs are free; proceeding now.', flush=True)
            return
        if wait:
            state = [(p['pid'], p['process']) for p in busy]
            dump(output/'gpu-wait.json', dict(state='waiting', pid=os.getpid(),
                                              waited_seconds=time.monotonic()-started, processes=busy))
            if state != previous or attempt % 60 == 0:
                text = '; '.join(f'GPU {p["gpu"]}: {p["process"]} PID {p["pid"]} ({p["memory"]})' for p in busy)
                print(f'[queue] Waiting for GPUs: {text}', flush=True)
                previous = state
            time.sleep(interval)
        elif attempt < 5:
            time.sleep(.2)
        else:
            break
        attempt += 1
    dump(output/'gpu-busy.json', dict(idle=False, devices=devices, processes=busy))
    details = '\n'.join(
        f'GPU {p["gpu"]}: PID {p["pid"]}, user={p["user"]}, memory={p["memory"]}, '
        f'program={p["process"]}, parent={p.get("ppid", "unknown")}' for p in busy)
    raise RuntimeError('selected GPUs have active compute processes; comparison not started\n'
                       + details + '\nDetails: ' + str(output/'gpu-busy.json'))


def gpu_preflight(args, output):
    sys.path.insert(0, str(ROOT/'pipeline'))
    from cuda_devices import resolve_devices
    devices = resolve_devices([int(x) for x in args.gpus.split(',')])
    inventory = subprocess.check_output(['nvidia-smi',
        '--query-gpu=uuid,name,driver_version,memory.total', '--format=csv,noheader'], text=True)
    check_idle(devices, output, wait=args.wait_gpus)
    return dict(devices=devices, inventory=inventory)


def describe(blocks):
    """Descriptive medians only; three demo pairs are not a significance test."""
    result = {}
    for name in ('pipeline-only', 'with-chain'):
        rows = [b['runs'][name] for b in blocks]
        result[name] = dict(
            median_pipeline_epochs_s=statistics.median(r['pipeline_epochs_s'] for r in rows),
            median_pipeline_ms=statistics.median(r['pipeline_ms'] for r in rows),
            median_total_ms=statistics.median(r['total_ms'] for r in rows),
            median_total_epochs_s=statistics.median(r['epochs']*1000/r['total_ms'] for r in rows),
            median_submit_ms=statistics.median(r['submit_ms'] for r in rows))
    return result


def compare(args, output, chain, addresses, sequencer, auditor, snapshots,
            prover, worker, prepare, keys, key_hashes, env, submit_proofs,
            *, common_setup_ms, preflight=None):
    sys.path.insert(0, str(ROOT/'pipeline'))
    from run import Runtime, parser

    count = len(args.gpus.split(','))*args.provers_per_gpu
    if args.queue_depth < count or args.epochs < 2*count:
        raise RuntimeError('--compare needs queue-depth >= total provers and epochs >= 2 * total provers')
    info = preflight if preflight is not None else gpu_preflight(args, output)
    devices, inventory = info['devices'], info['inventory']
    check_idle(devices, output, wait=args.wait_gpus)

    rng = random.Random(args.seed)
    orders = [rng.sample(['pipeline-only', 'with-chain'], 2) for _ in range(args.trials)]
    # Keep order effects balanced across the fixed pairs.
    for i in range(1, len(orders), 2):
        orders[i] = list(reversed(orders[i-1]))
    protocol = dict(
        n=args.n, real_accounts=args.accounts, gpus=devices, gpu_inventory=inventory,
        gpus_visible_env=os.environ.get('CUDA_VISIBLE_DEVICES'), epochs_per_case=args.epochs,
        trials=args.trials, seed=args.seed, order=orders,
        prover_workers=count, provers_per_gpu=args.provers_per_gpu,
        prover_threads=args.prover_threads, cpu_affinity=sorted(os.sched_getaffinity(0)),
        cpu_budget=args.cpu_budget, queue_depth=args.queue_depth,
        gpu_safety=args.gpu_safety, cuda_wait='sleep', key_sha256=key_hashes,
        snapshots={str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p, _ in snapshots},
        timing='Both cases share one initialized/warmed pool; snapshots, deployment and startup excluded. '
               'with-chain includes conversion, commitSnapshot, submitAudit, receipt/event/state checks. '
               'Negative tests and witness-equality checks are outside timed cases. '
               'Proofs are generated first, then submitted sequentially; no proof/submission overlap.',
        statistics='fixed demo pairs, descriptive medians; no significance claim')
    dump(output/'comparison-protocol.json', protocol)
    for name in ['PATH', 'ICICLE_BACKEND_INSTALL_DIR', 'ICI_PREFIX', 'LD_LIBRARY_PATH']:
        if name in env:
            os.environ[name] = env[name]
    runtime_args = parser().parse_args([
        *[str(p) for p, _ in snapshots], '--out', str(output/'compare-workers'),
        '--keys', str(keys), '--prover', str(worker), '--prepare', str(prepare),
        '--backend', 'gpu', '--gpus', args.gpus, '--mode', 'pipeline',
        '--provers-per-gpu', str(args.provers_per_gpu), '--prover-threads', str(args.prover_threads),
        '--queue-depth', str(args.queue_depth), '--epochs', str(args.epochs),
        '--warmup', str(max(args.warmup, count)), '--gpu-safety', args.gpu_safety,
        '--cuda-wait', 'sleep', '--timeout', '120'])
    print(f'[compare] Same pool: {len(devices)} GPUs, {count} provers, '
          f'{args.prover_threads} threads/prover, {args.cpu_budget} allocated CPUs', flush=True)
    runtime = Runtime(runtime_args)
    try:
        if any(w.ready.get('visible_cpus') != args.cpu_budget for w in runtime.provers):
            raise RuntimeError('prover CPU affinity differs from requested budget')
        smoke = output/'comparison-smoke'
        smoke.mkdir()
        shutil.copy2(output/'compare-workers/warmup-0.json', smoke/'epoch-000000.json')
        submit_proofs(chain, addresses, sequencer, auditor, snapshots, prover, keys,
                      key_hashes, smoke, smoke, env, 1, negative_checks=True, verbose=False)
        blocks = []
        for trial, order in enumerate(orders):
            block = dict(trial=trial, order=order, runs={})
            witness_paths = {}
            for case in order:
                target = output/f'compare-{trial:02d}-{case}'
                started = time.perf_counter()
                summary = runtime.batch(target, epochs=args.epochs)
                batch_ms = (time.perf_counter()-started)*1000
                if (summary['verified_proofs'] != args.epochs or summary['gpu_count'] != 2
                        or summary['prover_workers'] != count):
                    raise RuntimeError('batch did not use the planned resources or verify every proof')
                receipts = []
                submit_ms = 0.0
                if case == 'with-chain':
                    submit_started = time.perf_counter()
                    receipts = submit_proofs(
                        chain, addresses, sequencer, auditor, snapshots, prover, keys,
                        key_hashes, target, target, env, args.epochs,
                        epoch_base=2+trial*args.epochs, negative_checks=False, verbose=False)
                    submit_ms = (time.perf_counter()-submit_started)*1000
                elapsed = (time.perf_counter()-started)*1000
                row = dict(epochs=args.epochs, pipeline_ms=summary['elapsed_ms'],
                           pipeline_epochs_s=summary['epochs_per_second'],
                           pipeline_call_ms=batch_ms, submit_ms=submit_ms, total_ms=elapsed,
                           verified_proofs=summary['verified_proofs'],
                           onchain_verified=len(receipts), output=str(target))
                dump(target/'case-timing.json', row)
                block['runs'][case] = row
                witness_paths[case] = target
                print(f'[compare] pair {trial+1}/{args.trials} {case}: '
                      f'pipeline={summary["epochs_per_second"]:.3f} epochs/s; '
                      f'whole case={args.epochs*1000/elapsed:.3f} epochs/s; '
                      f'chain={submit_ms/1000:.3f}s', flush=True)
            # Verify the two timed cases really consumed identical prepared inputs.
            for i in range(args.epochs):
                a = (witness_paths['pipeline-only']/f'epoch-{i:06d}.bin').read_bytes()
                b = (witness_paths['with-chain']/f'epoch-{i:06d}.bin').read_bytes()
                if a != b:
                    raise RuntimeError('paired cases produced different witness bytes')
            block['witness_bytes_equal'] = True
            blocks.append(block)
            dump(output/'comparison-blocks.json', blocks)
        for path, _ in snapshots:
            if hashlib.sha256(path.read_bytes()).hexdigest() != protocol['snapshots'][str(path)]:
                raise RuntimeError('snapshot changed during comparison')
        stats = describe(blocks)
        result = dict(status='PASS', comparison='same-pool-pipeline-vs-chain',
                      settings=protocol, common_setup_ms=common_setup_ms,
                      shared_startup_and_warmup_ms=runtime.setup_ms,
                      timed_proofs=2*args.trials*args.epochs,
                      onchain_verified_epochs=args.trials*args.epochs,
                      negative_tests_passed=True, witnesses_equal=True, medians=stats)
        dump(output/'summary.json', result)
        print('[7/7] PASS: matched two-GPU comparison\n' + json.dumps(stats, indent=2)
              + f'\nArtifacts: {output}', flush=True)
    finally:
        runtime.close()
