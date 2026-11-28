#!/usr/bin/env python3
"""Integration: changing snapshots, root endianness, event ordering, fail-closed health."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

binary, root = sys.argv[1], Path(sys.argv[2])
sys.path.insert(0, str(root/'pipeline'))
spec = importlib.util.spec_from_file_location('runner', root/'pipeline/run.py')
runner = importlib.util.module_from_spec(spec); spec.loader.exec_module(runner)
with tempfile.TemporaryDirectory() as temp:
    temp = Path(temp)
    for n in (1, 2, 4, 1024):
        outputs = []
        for mode in ('serial', 'overlap'):
            w = runner.Worker([binary, str(n), mode, '0'], temp/f'{n}-{mode}.log')
            try:
                for epoch in range(3):
                    data = json.loads((root/'interfaces/test_vectors/accounts_example_n4.json').read_text())
                    data['n'] = n; data['accounts'] = data['accounts'][:min(n,2)]
                    data['block_number'] += epoch
                    data['accounts'][0]['collateral'] = str(500000000 + epoch)
                    src = temp/f'input-{n}-{epoch}.json'; src.write_text(json.dumps(data))
                    out = temp/f'{n}-{epoch}-{mode}.bin'
                    result = runner.prepare(w, src, out)
                    subprocess.run([sys.executable, str(root/'witness/tools/verify_witness.py'),
                                    str(src), str(out), '--interface', str(root/'interfaces/zk_interface.json'),
                                    '--require-root'], check=True, stdout=subprocess.DEVNULL)
                    if mode == 'serial': outputs.append(out.read_bytes())
                    else: assert out.read_bytes() == outputs[epoch]
                data['accounts'][0]['collateral'] = '1'
                src.write_text(json.dumps(data)); bad = temp/f'bad-{n}-{mode}.bin'
                try: runner.prepare(w, src, bad)
                except RuntimeError as e: assert 'unhealthy' in str(e)
                else: raise AssertionError('accepted unhealthy epoch')
                assert not bad.exists()
            finally: w.close()
    # Invalid device must be an error, never silently mapped to GPU 0.
    p = subprocess.run([binary, '4', 'overlap', '9999'], input='', text=True, capture_output=True)
    assert p.returncode != 0
print('PASS: repeated epochs, independent roots, byte equality, unhealthy rejection, invalid device')
