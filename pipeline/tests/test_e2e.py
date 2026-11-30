#!/usr/bin/env python3
"""Real proof integration tests. Run after building the CPU pipeline_prover."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]
prover = root/'out/pipeline_prover'
prepare = root/'build/pipeline/prepare_worker'

def call(*args, ok=True):
    p = subprocess.run(list(map(str,args)), cwd=root, capture_output=True, text=True, timeout=120)
    assert (p.returncode == 0) == ok, (args, p.stdout, p.stderr)
    return p

with tempfile.TemporaryDirectory() as d:
    d = Path(d); keys = d/'keys'
    call(prover,'setup',4,keys)
    inputs = []
    for i in range(3):
        data=json.loads((root/'interfaces/test_vectors/accounts_example_n4.json').read_text())
        data['block_number']+=i
        data['accounts'][0]['collateral']=str(500000000+i)
        p=d/f'epoch-{i}.json'; p.write_text(json.dumps(data)); inputs.append(p)
    for mode in ('serial','pipeline'):
        out=d/mode
        call(sys.executable,root/'pipeline/run.py',*inputs,'--mode',mode,'--keys',keys,
             '--out',out,'--epochs',6,'--queue-depth',2,'--prepare',prepare,'--prover',prover)
        summary=json.loads((out/'summary.json').read_text()); assert summary['verified_proofs']==6
        for i in range(6):
            proof=out/f'epoch-{i:06d}.json'
            call(prover,'verify',keys,proof)
            if mode=='pipeline':
                assert (out/f'epoch-{i:06d}.bin').read_bytes()==(d/'serial'/f'epoch-{i:06d}.bin').read_bytes()
    # Alter the public root without changing the proof; standalone verification must fail.
    proof=json.loads((d/'pipeline/epoch-000000.json').read_text())
    public=bytearray.fromhex(proof['public_witness_hex']); public[43]^=1
    proof['public_witness_hex']=public.hex(); tampered=d/'tampered.json'; tampered.write_text(json.dumps(proof))
    call(prover,'verify',keys,tampered,ok=False)
    # Corrupt a prepared witness: the Go handoff validator must reject it.
    witness=bytearray((d/'pipeline/epoch-000000.bin').read_bytes()); witness[43]^=1
    wrong=d/'wrong.bin'; wrong.write_bytes(witness)
    p=subprocess.run([str(prover),'serve',str(keys),'cpu'],
                     input=json.dumps(dict(witness=str(wrong),output=str(d/'wrong-proof.json')))+'\n',
                     text=True,capture_output=True,timeout=30)
    assert p.returncode!=0 and not (d/'wrong-proof.json').exists()
    # An unhealthy snapshot aborts the batch and cannot leave a successful summary.
    data['accounts'][0]['collateral']='1'; bad=d/'bad.json'; bad.write_text(json.dumps(data))
    call(sys.executable,root/'pipeline/run.py',bad,'--keys',keys,'--out',d/'rejected',ok=False)
    assert not (d/'rejected/summary.json').exists()
    assert not list((d/'rejected').glob('epoch-*.json'))
    # CPU builds must not silently label CPU work as GPU work.
    call(prover,'serve',keys,'gpu',ok=False)
print('PASS: 12 real proofs, serial/pipeline byte equality, standalone verification, corruption/health/backend rejection')
