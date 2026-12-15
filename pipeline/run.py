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
from cuda_devices import resolve_devices


class Worker:
    def __init__(self, command, log, env=None, timeout=600, wait_ready=True):
        self.timeout = timeout
        self.log_path = log
        self.log = open(log, 'w')
        self.p = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=self.log, env=env, text=True, bufsize=1)
        if wait_ready:
            self.wait_ready()

    def wait_ready(self):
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
        for file in (self.p.stdin, self.p.stdout, self.log):
            if not file.closed:
                try:
                    file.close()
                except BrokenPipeError:
                    # A failed worker may leave buffered input; still close every
                    # remaining worker and preserve the original computation error.
                    pass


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


class Runtime:
    """Resident CUDA preparation and proof workers, reusable across measured batches."""
    def __init__(self, args):
        self.args = args
        self.workers = []
        self.provers = []
        self.sources = [Path(p).resolve() for p in args.inputs]
        sizes = {json.loads(p.read_text())['n'] for p in self.sources}
        if len(sizes) != 1:
            raise ValueError('one circuit size per run; all input n must match')
        self.n = sizes.pop()
        self.out = Path(args.out).resolve()
        self.out.mkdir(parents=True, exist_ok=False)
        gpus = args.gpus.split(',')
        if not gpus or len(set(gpus)) != len(gpus) or any(not x.isdigit() for x in gpus):
            raise ValueError('--gpus must be distinct visible device ordinals')
        visible = os.environ.get('CUDA_VISIBLE_DEVICES')
        devices = visible.split(',') if visible is not None else None
        self.selected = [devices[int(x)] if devices is not None else x for x in gpus]
        if args.backend == 'gpu' and not all(d.startswith('GPU-') for d in self.selected):
            self.selected = [d['uuid'] for d in resolve_devices([int(x) for x in gpus])]
        if args.backend != 'gpu' and len(gpus) != 1:
            raise ValueError('multi-GPU measurements require --backend gpu')
        if args.placement == 'shared':
            self.prover_devices = list(self.selected)
        else:
            self.prover_devices = self.selected[1:] or self.selected
        if args.provers_per_gpu < 1:
            raise ValueError('--provers-per-gpu must be positive')
        self.prover_devices = [device for device in self.prover_devices for _ in range(args.provers_per_gpu)]
        if args.backend == 'none':
            self.prover_devices = []
        self.prep_mode = args.prep_mode or ('overlap' if args.mode == 'pipeline' else 'serial')
        start = time.perf_counter()
        try:
            parallel = args.startup == 'parallel'
            env = os.environ.copy()
            env['CUDA_VISIBLE_DEVICES'] = self.selected[0]
            env.pop('CUDA_LAUNCH_BLOCKING', None)
            self.prep = Worker([args.prepare, str(self.n), self.prep_mode, '0'],
                               self.out/'prepare.log', env, args.timeout, wait_ready=not parallel)
            self.workers.append(self.prep)
            if args.backend != 'none' and not args.keys:
                raise ValueError('--keys is required for real proofs')
            for i, device in enumerate(self.prover_devices):
                env = os.environ.copy()
                env['GOMAXPROCS'] = str(args.prover_threads)
                env['ZKLA_CUDA_WAIT_MODE'] = args.cuda_wait
                env.pop('ICICLE_STEP_PROFILE', None)
                env['CUDA_VISIBLE_DEVICES'] = device
                if args.backend == 'gpu':
                    env['CUDA_LAUNCH_BLOCKING'] = '1' if args.gpu_safety == 'blocking' else '0'
                worker = Worker([args.prover, 'serve', str(Path(args.keys).resolve()), args.backend],
                                self.out/f'prover-{i}.log', env, args.timeout, wait_ready=not parallel)
                self.workers.append(worker)
                self.provers.append(worker)
            if parallel:
                for worker in self.workers:
                    worker.wait_ready()
            self.load_workers_ms = (time.perf_counter()-start)*1000
            # Each prover owns a separate sequence of warmups; never issue concurrent
            # requests on a single JSON-lines connection.
            warmups = [[] for _ in self.provers]
            for i in range(max(args.warmup, len(self.provers), 1)):
                wp = self.out/f'warmup-{i}.bin'
                prepare(self.prep, self.sources[i % len(self.sources)], wp)
                if self.provers:
                    warmups[i % len(self.provers)].append(
                        {'witness': str(wp), 'output': str(self.out/f'warmup-{i}.json')})
            def warm(worker, requests):
                for request in requests:
                    if not worker.call(json.dumps(request)).get('verified'):
                        raise RuntimeError('warmup proof not verified')
            with cf.ThreadPoolExecutor(max_workers=max(1,len(self.provers)) if parallel else 1) as executor:
                futures = [executor.submit(warm, worker, requests)
                           for worker,requests in zip(self.provers,warmups)]
                for future in futures:
                    future.result()
            self.setup_ms = (time.perf_counter()-start)*1000
            (self.out/'startup.json').write_text(json.dumps({
                'strategy':args.startup, 'load_workers_ms':self.load_workers_ms,
                'warmup_ms':self.setup_ms-self.load_workers_ms, 'total_ms':self.setup_ms,
                'provers':[w.ready for w in self.provers]},indent=2)+'\n')
        except BaseException as error:
            (self.out/'FAILED.txt').write_text(str(error)+'\n')
            self.close()
            raise

    def close(self):
        for worker in reversed(self.workers):
            worker.close()
        self.workers.clear()

    def batch(self, out, mode=None, epochs=None, prover_indices=None):
        args = self.args
        mode = mode or args.mode
        epochs = epochs or args.epochs
        out = Path(out).resolve()
        out.mkdir(parents=True, exist_ok=False)
        try:
            return self._batch(out, mode, epochs, prover_indices)
        except BaseException as error:
            (out/'summary.json').unlink(missing_ok=True)
            (out/'FAILED.txt').write_text(str(error)+'\n')
            raise

    def _batch(self, out, mode, epochs, prover_indices=None):
        args = self.args
        if mode == 'phased' and epochs > args.queue_depth:
            raise ValueError('phased mode must hold all prepared epochs within the queue depth')
        prep = self.prep
        indices = list(range(len(self.provers))) if prover_indices is None else list(prover_indices)
        if (len(set(indices)) != len(indices) or any(i < 0 or i >= len(self.provers) for i in indices)
                or (self.provers and not indices)):
            raise ValueError('select distinct, existing prover indices')
        active_devices = [self.prover_devices[i] for i in indices]
        selected = list(dict.fromkeys([self.selected[0], *active_devices]))
        per_device = [active_devices.count(device) for device in dict.fromkeys(active_devices)]
        count = max(1, len(indices))
        pool = queue.Queue()
        for i in indices:
            pool.put((i, self.provers[i]))
        rows = []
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
        prepared = []
        with cf.ThreadPoolExecutor(max_workers=count) as executor:
            for epoch in range(epochs):
                # A future owns its witness until verification completes; bounded admission
                # prevents unbounded queued epochs when proving is much slower than preparation.
                while len(pending) >= args.queue_depth:
                    done, pending = cf.wait(pending, return_when=cf.FIRST_COMPLETED)
                    rows.extend(f.result() for f in done)
                src = self.sources[epoch % len(self.sources)]
                row = {'epoch': epoch, 'input': str(src), 'start_ms': now(),
                       'witness_path': str(out/f'epoch-{epoch:06d}.bin'),
                       'proof_path': str(out/f'epoch-{epoch:06d}.json')}
                result = prepare(prep, src, row['witness_path'])
                row.update({f'prep_{k}': v for k,v in result.items()})
                row['prepared_ms'] = now()
                if args.backend == 'none':
                    row['end_ms'] = row['prepared_ms']
                    rows.append(row)
                elif mode == 'serial':
                    rows.append(prove(row))
                elif mode == 'phased':
                    prepared.append(row)
                else:
                    pending.add(executor.submit(prove, row))
            # One batch barrier keeps preparation and proving disjoint while
            # allowing multiple proof workers to run after the barrier.
            for row in prepared:
                pending.add(executor.submit(prove, row))
            for f in cf.as_completed(pending):
                rows.append(f.result())
        elapsed = now()
        rows.sort(key=lambda r:r['epoch'])
        summary = {'mode': mode, 'prep_mode': self.prep_mode, 'backend': args.backend,
                   'n': self.n, 'epochs': epochs, 'gpu_count': len(selected), 'devices': selected,
                   'prover_workers': count if args.backend != 'none' else 0,
                   'provers_per_gpu': per_device[0] if per_device and len(set(per_device)) == 1 else None,
                   'active_prover_indices': indices,
                   'placement': args.placement, 'prover_devices': active_devices,
                   'total_prover_threads': count * args.prover_threads if args.backend != 'none' else 0,
                   'prover_threads': args.prover_threads, 'queue_depth': args.queue_depth,
                   'gpu_safety': args.gpu_safety, 'startup_and_warmup_ms': self.setup_ms,
                   'cuda_wait': args.cuda_wait,
                   'startup_strategy':args.startup, 'load_workers_ms':self.load_workers_ms,
                   'elapsed_ms': elapsed, 'epochs_per_second': epochs*1000/elapsed,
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


def run(args):
    # Preserve the CLI artifact layout, while the benchmark API can reuse Runtime.
    args.out = str(Path(args.out).resolve())
    runtime_args = argparse.Namespace(**vars(args))
    runtime_args.out = str(Path(args.out)/'workers')
    # Reserve the run directory before worker startup to reject stale artifacts.
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    runtime = None
    try:
        runtime = Runtime(runtime_args)
        return runtime._batch(out, args.mode, args.epochs)
    except BaseException as error:
        (out/'summary.json').unlink(missing_ok=True)
        (out/'FAILED.txt').write_text(str(error)+'\n')
        raise
    finally:
        if runtime is not None:
            runtime.close()


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('inputs', nargs='+', help='epoch snapshots, cycled in the supplied order')
    p.add_argument('--out', required=True, help='new run directory')
    p.add_argument('--mode', choices=['serial','phased','pipeline'], default='pipeline',
                   help='phased prepares the full batch before dispatching concurrent proofs')
    p.add_argument('--prep-mode', choices=['serial','overlap'], help='override for ablation')
    p.add_argument('--backend', choices=['cpu','gpu','none'], default='cpu')
    p.add_argument('--gpus', default='0', help='ordinals within current CUDA_VISIBLE_DEVICES')
    p.add_argument('--placement', choices=['dedicated','shared'], default='shared',
                   help='shared: a prover on every GPU; dedicated: reserve first GPU for preparation')
    p.add_argument('--prepare', default='build/pipeline/prepare_worker')
    p.add_argument('--prover', default='out/pipeline_prover')
    p.add_argument('--keys')
    p.add_argument('--epochs', type=int, default=12)
    p.add_argument('--warmup', type=int, default=2)
    p.add_argument('--startup', choices=['serial','parallel'], default='parallel',
                   help='load independent workers and warm provers concurrently')
    p.add_argument('--queue-depth', type=int, default=2, help='max in-flight proofs (plus one preparation)')
    p.add_argument('--prover-threads', type=int, default=8, help='GOMAXPROCS per worker, keep fixed in comparisons')
    p.add_argument('--provers-per-gpu', type=int, default=1, help='independent proving processes per GPU; divide total CPU budget accordingly')
    p.add_argument('--gpu-safety', choices=['blocking','async'], default='blocking',
                   help='blocking is the member 3 workaround for repeated ICICLE proves')
    p.add_argument('--cuda-wait', choices=['auto','sleep'], default='auto',
                   help='host wait policy; sleep releases CPU time while waiting for CUDA')
    p.add_argument('--timeout', type=float, default=600, help='seconds per worker response')
    return p

if __name__ == '__main__':
    args = parser().parse_args()
    if min(args.epochs,args.queue_depth,args.prover_threads,args.warmup) < 1 or args.timeout <= 0:
        raise SystemExit('epochs, warmup, queue-depth, prover-threads and timeout must be positive')
    run(args)
