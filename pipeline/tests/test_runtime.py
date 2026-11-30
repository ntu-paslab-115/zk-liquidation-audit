#!/usr/bin/env python3
"""Exercise resident multi-prover dispatch with two real CPU provers and GPU preparation."""
import csv
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/'pipeline'))
from run import Runtime, Worker, parser
with tempfile.TemporaryDirectory() as directory:
    temp=Path(directory)
    args=parser().parse_args([str(root/'interfaces/test_vectors/accounts_example_n4.json'),
        '--keys',str(root/'out/keys-4'),'--out',str(temp/'workers'),
        '--backend','cpu','--prover',str(root/'out/pipeline_prover'),
        '--prepare',str(root/'build/pipeline/prepare_worker'),'--queue-depth','4','--provers-per-gpu','2'])
    runtime=Runtime(args)
    try:
        # Two real CPU workers exercise multiple provers per device without needing a second GPU.
        pids=[w.p.pid for w in runtime.provers]
        for batch in range(3):
            out=temp/f'batch-{batch}'
            indices = [1] if batch == 1 else [0, 1]
            r=runtime.batch(out,epochs=8,prover_indices=indices)
            assert r['verified_proofs']==8 and r['prover_workers']==len(indices) and r['gpu_count']==1
            assert r['active_prover_indices'] == indices
            assert [w.p.pid for w in runtime.provers]==pids
            rows=list(csv.DictReader((out/'epochs.csv').open()))
            assert {r['prover_worker'] for r in rows}==set(map(str, indices))
            for file in out.glob('epoch-*.json'):
                subprocess.run([args.prover,'verify',args.keys,str(file)],check=True,stdout=subprocess.DEVNULL)
        for i, indices in enumerate(([], [2], [0, 0], [-1])):
            try: runtime.batch(temp/f'invalid-{i}',epochs=1,prover_indices=indices)
            except ValueError: pass
            else: raise AssertionError('invalid worker selection accepted')
        bad=json.loads((root/'interfaces/test_vectors/accounts_example_n4.json').read_text())
        bad['accounts'][0]['collateral']='1'
        src=temp/'bad.json';src.write_text(json.dumps(bad))
        runtime.sources=[src]
        try: runtime.batch(temp/'bad',epochs=2)
        except RuntimeError: pass
        else: raise AssertionError('unhealthy epoch accepted')
        assert not (temp/'bad/summary.json').exists()
    finally: runtime.close()
print('PASS: resident workers reused over 3 batches; 24 real proofs verified; both workers used; health rejection')
