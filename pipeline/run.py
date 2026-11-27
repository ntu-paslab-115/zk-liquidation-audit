#!/usr/bin/env python3
"""Bounded epoch pipeline; workers and keys stay resident outside the timed window."""
import argparse
import concurrent.futures as cf
import csv
import json
import os
from pathlib import Path
import queue
import selectors
import subprocess
import time


class Worker:
    def __init__(self, command, log, env=None, timeout=600):
        self.timeout = timeout
        self.log_path = log
        self.log = open(log, 'w')
        self.p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=self.log, env=env, text=True, bufsize=1)
        try:
            self.ready = self.receive()
            if not self.ready.get('ready'):
                raise RuntimeError(f'worker did not become ready: {self.ready}')
        except BaseException:
            self.close()
            raise

    def receive(self):
        with selectors.DefaultSelector() as selector:
            selector.register(self.p.stdout, selectors.EVENT_READ)
            if not selector.select(self.timeout):
                self.p.kill()
                raise TimeoutError(f'worker timeout; see {self.log_path}')
        line = self.p.stdout.readline()
        if not line:
            raise RuntimeError(f'worker exited unexpectedly; see {self.log_path}')
        return json.loads(line)

    def call(self, request):
        self.p.stdin.write(request + '\n')
        self.p.stdin.flush()
        return self.receive()

    def close(self):
        if self.p.poll() is None:
            self.p.terminate()
            try:
                self.p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.p.kill()
                self.p.wait()
        self.p.stdin.close()
        self.p.stdout.close()
        self.log.close()


def prepare(worker, source, output):
    # std::quoted escapes quotes and backslashes, but does not decode JSON escapes.
    for path in (source, output):
        if any(c in str(path) for c in ('\n', '\r', '\0')):
            raise ValueError('paths must not contain newlines or NUL')
    def quoted(path):
        return '"' + str(path).replace('\\', '\\\\').replace('"', '\\"') + '"'
    result = worker.call(f'{quoted(source)} {quoted(output)}')
    if result['unhealthy']:
        raise RuntimeError(f"snapshot rejected: {result['unhealthy']} unhealthy accounts")
    return result


def run(args):
    sources = [Path(p).resolve() for p in args.inputs]
    sizes = {json.loads(p.read_text())['n'] for p in sources}
    if len(sizes) != 1:
        raise ValueError('one circuit size per run; all input n must match')
    n = sizes.pop()
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=False)  # Never confuse stale proofs with this run.
    gpus = args.gpus.split(',')
    if not gpus or len(set(gpus)) != len(gpus) or any(not x.isdigit() for x in gpus):
        raise ValueError('--gpus must be distinct visible device ordinals, e.g. 0,1')
    # Respect a pre-existing SLURM/CUDA allocation, including UUIDs and MIG IDs.
    visible = os.environ.get('CUDA_VISIBLE_DEVICES')
    devices = visible.split(',') if visible is not None else None
    selected = [devices[int(x)] if devices is not None else x for x in gpus]
    if args.backend != 'gpu' and len(gpus) != 1:
        raise ValueError('multi-GPU measurements require --backend gpu')
    count = max(1, len(gpus)-1) if args.backend == 'gpu' else 1
    start = time.perf_counter()
    workers, rows = [], []
    pool = queue.Queue()
    try:
        env = os.environ.copy()
        env['CUDA_VISIBLE_DEVICES'] = selected[0]
        # Keep the ICICLE workaround local to proving processes.
        env.pop('CUDA_LAUNCH_BLOCKING', None)
        prep_mode = args.prep_mode or ('serial' if args.mode == 'serial' else 'overlap')
        prep = Worker([args.prepare, str(n), prep_mode, '0'], out/'prepare.log', env, args.timeout)
        workers.append(prep)
        if args.backend != 'none':
            if not args.keys:
                raise ValueError('--keys is required for real proofs; run pipeline_prover setup first')
            for i in range(count):
                env = os.environ.copy()
                env['GOMAXPROCS'] = str(args.prover_threads)
                env.pop('ICICLE_STEP_PROFILE', None)
                env['CUDA_VISIBLE_DEVICES'] = selected[min(i+1, len(selected)-1)]
                if args.backend == 'gpu':
                    env['CUDA_LAUNCH_BLOCKING'] = '1' if args.gpu_safety == 'blocking' else '0'
                worker = Worker([args.prover, 'serve', str(Path(args.keys).resolve()), args.backend],
                                out/f'prover-{i}.log', env, args.timeout)
                workers.append(worker)
                pool.put((i, worker))
        for i in range(max(args.warmup, count if args.backend != 'none' else 1)):
            wp = out/f'warmup-{i}.bin'
            prepare(prep, sources[i % len(sources)], wp)
            if args.backend != 'none':
                wi, w = pool.get()
                result = w.call(json.dumps({'witness': str(wp), 'output': str(out/f'warmup-{i}.json')}))
                if not result.get('verified'):
                    raise RuntimeError('warmup proof not verified')
                pool.put((wi, w))
        setup_ms = (time.perf_counter()-start)*1000
        origin = time.perf_counter()
        def now():
            return (time.perf_counter()-origin)*1000
        def prove(row):
            wi, w = pool.get()
            try:
                row['prover_worker'] = wi
                row['prove_start_ms'] = now()
                result = w.call(json.dumps({'witness': row['witness_path'], 'output': row['proof_path']}))
                if not result.get('verified'):
                    raise RuntimeError('proof not verified')
                row.update({f'proof_{k}': v for k,v in result.items()})
                row['end_ms'] = now()
                return row
            finally:
                pool.put((wi, w))
        pending = set()
        with cf.ThreadPoolExecutor(max_workers=count) as executor:
            for epoch in range(args.epochs):
                # A future owns its witness until verification completes; bounded admission
                # prevents unbounded queued epochs when proving is much slower than preparation.
                while len(pending) >= args.queue_depth:
                    done, pending = cf.wait(pending, return_when=cf.FIRST_COMPLETED)
                    rows.extend(f.result() for f in done)
                src = sources[epoch % len(sources)]
                row = {'epoch': epoch, 'input': str(src), 'start_ms': now(),
                       'witness_path': str(out/f'epoch-{epoch:06d}.bin'),
                       'proof_path': str(out/f'epoch-{epoch:06d}.json')}
                result = prepare(prep, src, row['witness_path'])
                row.update({f'prep_{k}': v for k,v in result.items()})
                row['prepared_ms'] = now()
                if args.backend == 'none':
                    row['end_ms'] = row['prepared_ms']
                    rows.append(row)
                elif args.mode == 'serial':
                    rows.append(prove(row))
                else:
                    pending.add(executor.submit(prove, row))
            for f in cf.as_completed(pending):
                rows.append(f.result())
        elapsed = now()
        rows.sort(key=lambda r:r['epoch'])
        summary = {'mode': args.mode, 'prep_mode': prep_mode, 'backend': args.backend,
                   'n': n, 'epochs': args.epochs, 'gpu_count': len(gpus), 'devices': selected,
                   'prover_workers': count if args.backend != 'none' else 0,
                   'prover_threads': args.prover_threads, 'queue_depth': args.queue_depth,
                   'gpu_safety': args.gpu_safety, 'startup_and_warmup_ms': setup_ms,
                   'elapsed_ms': elapsed, 'epochs_per_second': args.epochs*1000/elapsed,
                   'verified_proofs': sum(bool(r.get('proof_verified')) for r in rows),
                   'mean_latency_ms': sum(r['end_ms']-r['start_ms'] for r in rows)/len(rows)}
        with open(out/'epochs.csv', 'w') as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader(); writer.writerows(rows)
        trace = []
        for r in rows:
            for name,lane,a,b in [('prepare', 0, 'start_ms', 'prepared_ms'),
                                 ('prove + verify', 1+r.get('prover_worker',0), 'prove_start_ms', 'end_ms')]:
                if a in r:
                    trace.append({'name': name, 'cat': 'host_stage', 'ph': 'X', 'pid': 1, 'tid': lane,
                                  'ts': r[a]*1000, 'dur': (r[b]-r[a])*1000, 'args': {'epoch': r['epoch']}})
        (out/'trace.json').write_text(json.dumps({'traceEvents': trace}))
        (out/'summary.json').write_text(json.dumps(summary, indent=2)+'\n')
        print(json.dumps(summary, indent=2))
        return summary
    except BaseException as error:
        (out/'summary.json').unlink(missing_ok=True)
        (out/'FAILED.txt').write_text(str(error)+'\n')
        raise
    finally:
        for w in reversed(workers):
            w.close()


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('inputs', nargs='+', help='epoch snapshots, cycled in the supplied order')
    p.add_argument('--out', required=True, help='new run directory')
    p.add_argument('--mode', choices=['serial','pipeline'], default='pipeline')
    p.add_argument('--prep-mode', choices=['serial','overlap'], help='override for ablation')
    p.add_argument('--backend', choices=['cpu','gpu','none'], default='cpu')
    p.add_argument('--gpus', default='0', help='ordinals within current CUDA_VISIBLE_DEVICES')
    p.add_argument('--prepare', default='build/pipeline/prepare_worker')
    p.add_argument('--prover', default='out/pipeline_prover')
    p.add_argument('--keys')
    p.add_argument('--epochs', type=int, default=12)
    p.add_argument('--warmup', type=int, default=2)
    p.add_argument('--queue-depth', type=int, default=2, help='max in-flight proofs (plus one preparation)')
    p.add_argument('--prover-threads', type=int, default=8, help='GOMAXPROCS per worker, keep fixed in comparisons')
    p.add_argument('--gpu-safety', choices=['blocking','async'], default='blocking',
                   help='blocking is the member 3 workaround for repeated ICICLE proves')
    p.add_argument('--timeout', type=float, default=600, help='seconds per worker response')
    return p

if __name__ == '__main__':
    args = parser().parse_args()
    if min(args.epochs,args.queue_depth,args.prover_threads,args.warmup) < 1 or args.timeout <= 0:
        raise SystemExit('epochs, warmup, queue-depth, prover-threads and timeout must be positive')
    run(args)
