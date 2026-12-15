#!/usr/bin/env bash
# Run from the project root with the patched ICICLE libraries already installed.
set -euo pipefail
source pipeline/prover/env_icicle.sh
python3 pipeline/scripts/patch_icicle_lifetimes.py
# Instrument only the experiment binary. The module cache and the normal Go
# overlay stay unchanged. Each resident worker handles one request at a time.
python3 - <<'PY'
import json
from pathlib import Path

base = Path("out/gnark-overlay").resolve()
overlay = json.loads((base / "overlay.json").read_text())
files = overlay["Replace"]

def instrument(src, dest, replacements):
    text = src.read_text()
    for old, new in replacements:
        if text.count(old) != 1:
            raise SystemExit(f"Unexpected source in {src}: {old}")
        text = text.replace(old, new)
    dest.write_text(text)

src = base / "icicle.go"
original, = [path for path, replacement in files.items() if replacement == str(src)]
call = "_solution, err := r1cs.Solve(fullWitness, solverOpts...)"
instrument(src, base / "measure.go", [
    ("const HasIcicle = true", "const HasIcicle = true\n\nvar ObserveSolve func(time.Duration)"),
    (call, "solveStart := time.Now()\n\t" + call +
     "\n\tif ObserveSolve != nil { ObserveSolve(time.Since(solveStart)) }"),
])
files[original] = str(base / "measure.go")
main = Path("pipeline/prover/main.go").resolve()
instrument(main, base / "main.go", [
    ('"github.com/consensys/gnark/backend"', '"github.com/consensys/gnark/backend"\n\t"github.com/consensys/gnark/backend/groth16/bn254/icicle"'),
    ('proof, e := groth16.Prove', '''var solveTime time.Duration
        icicle.ObserveSolve = func(elapsed time.Duration) { solveTime = elapsed }
        proof, e := groth16.Prove'''),
    ('"prove_ms": proveMS', '"solve_ms": float64(solveTime.Nanoseconds()) / 1e6, "prove_ms": proveMS'),
])
files[str(main)] = str(base / "main.go")
(base / "measure.json").write_text(json.dumps(overlay, indent=2))
PY
go -C pipeline/prover build -overlay="$PWD/out/gnark-overlay/measure.json" -tags=icicle -o "$PWD/out/ablation_gpu" .
go -C pipeline/prover build -o "$PWD/out/ablation_cpu" .
