#!/usr/bin/env python3
"""Re-verify all measured proofs on CPU and reduce paired H100 experiments."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import gzip
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import statistics as st
import struct
import subprocess

from paired_benchmark import analyze


def read(path):
    return json.loads(path.read_bytes())


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, context):
    if not ok:
        raise ValueError(f'Inconsistent or incomplete measurement: {context}')


def write_rows(path, rows):
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'wt', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def verify_cpu(root, verifier, path):
    result = subprocess.run([verifier, 'verify', root/'keys', path],
                            env=dict(os.environ, GOMAXPROCS='2'), check=True,
                            capture_output=True, timeout=30)
    require(json.loads(result.stdout).get('verified') is True, path)
    return digest(path.read_bytes())


def batch(path, cfg, protocol, run, witnesses, inputs):
    n, k = protocol['epochs'], cfg['k']
    require(read(path/'summary.json') == run, path)
    require(run['n'] == 1024 and run['verified_proofs'] == run['epochs'] == n
            and run['backend'] == 'gpu' and run['prover_workers'] == k
            and run['prover_threads'] == cfg['threads'] and run['mode'] == cfg['mode']
            and run['prep_mode'] == cfg['prep'] and run['devices'] == [protocol['device']['uuid']]
            and run['prover_devices'] == run['devices'] * k
            and math.isclose(run['epochs_per_second'], 1000*n/run['elapsed_ms']), path)
    with (path/'epochs.csv').open() as f:
        rows = list(csv.DictReader(f))
    require(len(rows) == n and {int(r['prover_worker']) for r in rows} == set(range(k)), path)
    for i, r in enumerate(rows):
        stem = path/f'epoch-{i:06d}'
        w = stem.with_suffix('.bin').read_bytes()
        public = bytes.fromhex(read(stem.with_suffix('.json'))['public_witness_hex'])
        name = Path(r['input']).name
        require(int(r['epoch']) == i and name == sorted(inputs)[i % len(inputs)]
                and r['proof_verified'] == 'True' and r['prep_unhealthy'] == '0'
                and 0 < float(r['proof_solve_ms']) <= float(r['proof_prove_ms']), stem)
        require(len(w) == 12 + (3 + 5*1024)*32 and w[:12] == struct.pack('>III', 3, 5120, 5123)
                and w[12:44].hex() == r['prep_root']
                and public == struct.pack('>III', 3, 0, 3) + w[12:108]
                and int.from_bytes(w[44:76], 'big') == int(inputs[name]['price'])
                and int.from_bytes(w[76:108], 'big') == int(inputs[name]['block_number']), stem)
        require(witnesses.setdefault(name, w) == w, stem)
        r['input'] = name
        del r['witness_path'], r['proof_path']

    def values(key):
        return [float(r[key]) for r in rows]

    starts, prepared = values('start_ms'), values('prepared_ms')
    dispatched, ends = values('prove_start_ms'), values('end_ms')
    require(all(0 <= s <= p <= d < e <= run['elapsed_ms']
                for s, p, d, e in zip(starts, prepared, dispatched, ends)), path)
    if cfg['mode'] == 'phased':
        require(max(prepared) <= min(dispatched), path)
    elif cfg['mode'] == 'serial':
        require(all(e <= s for e, s in zip(ends, starts[1:])), path)
    else:
        require(any(max(s, d) < min(p, e) for s, p in zip(starts, prepared)
                    for d, e in zip(dispatched, ends)), path)
    span = max(ends) - min(dispatched)
    service = [e-d for e, d in zip(ends, dispatched)]
    return rows, dict(k=k, threads=cfg['threads'], epochs=n, epochs_s=run['epochs_per_second'],
                      elapsed_ms=run['elapsed_ms'], prep_ms_per_epoch=st.mean(p-s for s, p in zip(starts, prepared)),
                      solve_median_ms=st.median(values('proof_solve_ms')), solve_mean_ms=st.mean(values('proof_solve_ms')),
                      prove_mean_ms=st.mean(values('proof_prove_ms')), service_mean_ms=st.mean(service),
                      cpu_ms_per_proof=st.mean(values('proof_cpu_ms')), prover_span_ms=span,
                      span_ms_per_epoch=span/n, mean_active_provers=sum(service)/span,
                      mean_latency_ms=run['mean_latency_ms'])


def summarize(batches, blocks, protocol):
    def compare(ref, case):
        pairs = [dict(baseline=b[ref], optimized=b[case]) for b in blocks]
        stats = analyze(pairs, len(protocol['orders']), protocol['seed'])
        return dict(speedup=stats['geometric_mean_speedup'], ci95=stats['paired_percentile_bootstrap_95ci'])

    stats = {}
    for name in protocol['configs']:
        rows = [r for r in batches if r['case'] == name]
        stats[name] = {key: st.median(r[key] for r in rows) for key in rows[0]
                       if key not in ('case', 'block', 'position')}
        stats[name]['relative_to_a'] = compare('a', name)
    return dict(batch_medians=stats, comparisons={f'{name}/{ref}': compare(ref, name)
                for ref, name in [('c1', 'c8'), ('c1-t2', 'c8'), ('c8', 'c8-streams'),
                                  ('c8-streams', 'd'), ('c8', 'd'), ('b', 'd')]})


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('root', type=Path, help='job directory containing keys/vk.bin, inputs/ and timing/')
    cli.add_argument('--verifier', type=Path, required=True)
    cli.add_argument('--out', type=Path, required=True)
    args = cli.parse_args()
    root, out = args.root, args.out
    timing = root/'timing'
    protocol, blocks = read(timing/'protocol.json'), read(timing/'blocks.json')
    require(len(blocks) == len(protocol['orders']) == 8 and len(protocol['cpus']) == 16 and
            protocol['epochs'] == 48 and not protocol['profile'], 'protocol')
    require(digest((root/'keys/vk.bin').read_bytes()) == protocol['keys_sha256']['vk.bin'], 'vk')
    inputs, witnesses, batches, epochs, proofs = {}, {}, [], [], []
    for p, checksum in protocol['inputs_sha256'].items():
        src = root/'inputs'/Path(p).name
        require(digest(src.read_bytes()) == checksum, src)
        inputs[src.name] = read(src)
    for i, (order, block) in enumerate(zip(protocol['orders'], blocks)):
        require(list(block) == order and set(order) == set(protocol['configs']), i)
        for position, name in enumerate(order):
            path = timing/f'trial-{i:02d}-{name}'
            cfg = protocol['configs'][name]
            rows, metrics = batch(path, cfg, protocol, block[name], witnesses, inputs)
            batches.append(dict(block=i, position=position, case=name, **metrics))
            for j, row in enumerate(rows):
                epochs.append(dict(block=i, case=name, **row))
                proofs.append(path/f'epoch-{j:06d}.json')
    print(f'Rechecking {len(proofs)} proofs on CPU', flush=True)
    with ThreadPoolExecutor(max_workers=4) as pool:
        for row, sha in zip(epochs, pool.map(lambda p: verify_cpu(root, args.verifier, p), proofs)):
            row['proof_sha256'] = sha
    result = summarize(batches, blocks, protocol)
    result.update(cpu_verified=len(proofs), verifier_sha256=digest(args.verifier.read_bytes()),
                  witness_sha256={k: digest(v) for k, v in witnesses.items()})
    out.mkdir(exist_ok=True, parents=True)
    write_rows(out/'epochs.csv.gz', epochs)
    write_rows(out/'batches.csv', batches)
    for src in (timing/'protocol.json', timing/'blocks.json', timing/'workers.json', root/'environment.txt'):
        shutil.copyfile(src, out/src.name)
    (out/'statistics.json').write_text(json.dumps(result, indent=2) + '\n')
    print(f'Verified {len(proofs)} proofs and {len(batches)} batches on {protocol["host"]}')


if __name__ == '__main__':
    main()
