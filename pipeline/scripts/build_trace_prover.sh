#!/usr/bin/env bash
# Run build_ablation.sh first. Create a separate root for tracing a Go process.
# Go normally exits without running C atexit callbacks. After the last verified
# proof and EOF, return through libc so Nsight can drain the CUDA trace buffers.
set -euo pipefail
source pipeline/prover/env_icicle.sh
trace="$PWD/out/trace-build"
mkdir -p "$trace/out/gnark-overlay"
ln -s "$PWD/pipeline" "$PWD/build" "$trace/"
for item in epochs-1024 keys-1024 icicle-install ablation_cpu; do
    ln -s "$PWD/out/$item" "$trace/out/"
done
cp out/gnark-overlay/{measure,device}.go "$trace/out/gnark-overlay/"
python3 - <<'PY'
import json
from pathlib import Path
src = Path('out/gnark-overlay')
dst = Path('out/trace-build/out/gnark-overlay').resolve()
overlay = json.loads((src/'measure.json').read_text())
s = (src/'main.go').read_text()
assert s.count('check(scanner.Err())') == s.count('package main') == 1
s = s.replace('package main', 'package main\n\n// #include <stdlib.h>\nimport "C"')
s = s.replace('check(scanner.Err())', 'check(scanner.Err())\n\tC.exit(0)')
(dst/'main.go').write_text(s)
overlay['Replace'][str(Path('pipeline/prover/main.go').resolve())] = str(dst/'main.go')
(dst/'measure.json').write_text(json.dumps(overlay, indent=2))
PY
go -C pipeline/prover build -overlay="$trace/out/gnark-overlay/measure.json" -tags=icicle -o "$trace/out/ablation_gpu" .
