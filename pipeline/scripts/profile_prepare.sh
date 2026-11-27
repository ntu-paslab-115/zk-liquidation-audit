#!/usr/bin/env bash
# Run on a GPU workstation, or inside an allocated Slurm job on Nano 5.
set -euo pipefail
if [[ $# != 3 ]]; then echo 'usage: profile_prepare.sh N INPUTS_DIRECTORY NEW_OUTPUT_DIRECTORY' >&2; exit 2; fi
profile_n=$1
profile_inputs=$2
profile_out=$3
mkdir "$profile_out"
python3 - "$profile_inputs" "$profile_out" <<'PY'
from pathlib import Path
import sys
inputs=sorted(Path(sys.argv[1]).glob('accounts-*.json'));out=Path(sys.argv[2]).resolve()
assert inputs,'no snapshots'
with (out/'requests.txt').open('w') as f:
    for i,src in enumerate(inputs):
        def quoted(x):return '"'+str(x).replace('\\','\\\\').replace('"','\\"')+'"'
        f.write(quoted(src.resolve())+' '+quoted(out/f'epoch-{i}.bin')+'\n')
PY
nsys profile --trace=cuda --sample=none --cpuctxsw=none --output="$profile_out/prepare" \
  build/pipeline/prepare_worker "$profile_n" overlap 0 < "$profile_out/requests.txt" > "$profile_out/nsys.log" 2>&1
nsys export --type sqlite --output="$profile_out/prepare.sqlite" "$profile_out/prepare.nsys-rep"
python3 pipeline/scripts/analyze_profile.py "$profile_out/prepare.sqlite" --out "$profile_out"
