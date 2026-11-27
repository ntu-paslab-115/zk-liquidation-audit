#!/usr/bin/env bash
# Use only on an authorized, idle four-GPU lab workstation (never Nano 5 login nodes).
set -euo pipefail
if [[ $# != 1 ]]; then echo 'usage: lab_scaling.sh NEW_OUTPUT_DIRECTORY' >&2; exit 2; fi
cd "$(dirname "$0")/../.."
source env.sh
export ICI_PREFIX="$PWD/out/icicle-install"
source prover/env_icicle.sh
lab_busy=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)
if [[ -n "$lab_busy" ]]; then echo 'GPU compute processes are active; choose an idle authorized allocation.' >&2; exit 1; fi
python pipeline/scripts/scaling.py out/epochs-1024/*.json --keys out/keys-1024 \
  --counts 1,2,4 --total-threads 16 --trials 8 --epochs 24 --out "$1"
python pipeline/scripts/plot_scaling.py "$1"
