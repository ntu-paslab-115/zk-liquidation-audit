#!/usr/bin/env bash
# Use only on an authorized, idle two-GPU lab workstation (never Nano 5 login nodes).
set -euo pipefail
if [[ $# != 1 ]]; then echo 'usage: lab_scaling.sh NEW_OUTPUT_DIRECTORY' >&2; exit 2; fi
cd "$(dirname "$0")/../.."
source env.sh
export ICI_PREFIX="$PWD/out/icicle-install"
source pipeline/prover/env_icicle.sh
# The driver resolves CUDA UUIDs and checks only the selected pair for active jobs.
export CUDA_VISIBLE_DEVICES="${CUDA_VISIBLE_DEVICES:-0,1}"
python pipeline/scripts/three_way.py out/epochs-1024/*.json --keys out/keys-1024 \
  --trials 8 --epochs 12 --out "$1"
python pipeline/scripts/verify_three_way.py "$1" --keys out/keys-1024
python pipeline/scripts/plot_three_way.py "$1" --title 'Lab workstation'
