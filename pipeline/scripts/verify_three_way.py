#!/usr/bin/env python3
"""Independently CPU-verify downloaded timed proofs and recheck witness equality."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import subprocess
from three_way import summarize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('result', type=Path)
    parser.add_argument('--keys', required=True, type=Path)
    parser.add_argument('--verifier', default='out/pipeline_prover')
    args = parser.parse_args()
    root = args.result
    protocol = json.loads((root/'protocol.json').read_text())
    blocks = json.loads((root/'blocks.json').read_text())
    configs = protocol['configs']
    assert summarize(blocks, protocol['trials'], protocol['seed'], protocol['comparisons']) == json.loads((root/'statistics.json').read_text())
    for name, expected in protocol['key_sha256'].items():
        assert hashlib.sha256((args.keys/name).read_bytes()).hexdigest() == expected
    proofs = []
    for index, block in enumerate(blocks):
        assert block['order'] == protocol['orders'][index]
        for name in configs:
            dest = root/f'trial-{index:02d}-{name}'
            assert json.loads((dest/'summary.json').read_text()) == block['runs'][name]
            found = sorted(dest.glob('epoch-*.json'))
            assert len(found) == protocol['epochs'] == block['runs'][name]['verified_proofs']
            if protocol.get('shared_pool'):
                affinity = json.loads((dest/'cpu-affinity.json').read_text())
                expected_cpus = protocol['inherited_cpu_affinity'][:configs[name]['cpu_budget']]
                policy = json.loads((dest/'cpu-affinity-policy.json').read_text())
                assert affinity and set(affinity) == set(policy)
                assert all(mask == policy[pid] for pid, tasks in affinity.items() for mask in tasks.values())
                assert set().union(*map(set, policy.values())) == set(expected_cpus)
                if configs[name].get('cpu_placement') == 'per-gpu':
                    half = len(expected_cpus)//2
                    assert all(mask in (expected_cpus[:half], expected_cpus[half:]) for mask in policy.values())
                else:
                    assert all(mask == expected_cpus for mask in policy.values())
                indices = configs[name].get('active_prover_indices')
                if indices is not None:
                    assert block['runs'][name]['active_prover_indices'] == indices
                    assert block['runs'][name]['prover_workers'] == len(indices)
                assert block['runs'][name]['gpu_count'] == len(configs[name]['gpus'].split(','))
            proofs.extend(found)
        for epoch in range(protocol['epochs']):
            witnesses = [(root/f'trial-{index:02d}-{name}'/f'epoch-{epoch:06d}.bin').read_bytes() for name in configs]
            assert all(w == witnesses[0] for w in witnesses)
    env = dict(os.environ, GOMAXPROCS='2')
    def verify(path):
        p = subprocess.run([args.verifier, 'verify', str(args.keys), str(path)],
                           env=env, capture_output=True, text=True, timeout=30, check=True)
        assert json.loads(p.stdout)['verified'] is True
        return str(path.relative_to(root)), hashlib.sha256(path.read_bytes()).hexdigest()
    with ThreadPoolExecutor(max_workers=4) as pool:
        manifest = dict(pool.map(verify, proofs))
    result = {'cpu_verified_proofs': len(manifest), 'witnesses_equal': True,
              'statistics_recomputed': True, 'proof_sha256': manifest}
    (root/'offline-validation.json').write_text(json.dumps(result, indent=2)+'\n')
    print(f'CPU verified {len(manifest)} proofs; witness equality, keys and statistics confirmed')


if __name__ == '__main__':
    main()
