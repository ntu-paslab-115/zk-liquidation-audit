#!/usr/bin/env bash
#SBATCH --job-name=zkla-pipeline
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=32
#SBATCH --gres=gpu:2
#SBATCH --time=01:00:00
#SBATCH --output=zkla-pipeline-%j.log
# Submit from the repository root, adding your actual account/partition:
# sbatch -A YOUR_ACCOUNT -p YOUR_PARTITION pipeline/scripts/nano5.sbatch
# Request 1 or 4 GPUs with --gres=gpu:1 / --gres=gpu:4; set PIPELINE_GPUS accordingly.
set -euo pipefail
cd "${SLURM_SUBMIT_DIR:?submit from repository root}"
source env.sh
cmake -S . -B build -DZKLA_CUDA_ARCHS=90
cmake --build build -j 8
ctest --test-dir build --output-on-failure
ZKLA_ICICLE_ARCH=90 bash pipeline/scripts/build_prover.sh gpu
export ICI_PREFIX="$PWD/out/icicle-install"
source prover/env_icicle.sh
N=${PIPELINE_N:-1024}
GPU_LIST=${PIPELINE_GPUS:-0,1}
TAG="nano5-${SLURM_JOB_ID}-n${N}"
python pipeline/scripts/gen_epochs.py --n "$N" --out "out/$TAG-input"
# Keys are generated once and reused by all workers and both comparison modes.
GOMAXPROCS=8 out/pipeline_prover setup "$N" "out/$TAG-keys"
python pipeline/scripts/benchmark.py out/"$TAG-input"/*.json \
  --keys "out/$TAG-keys" --backend gpu --gpus "$GPU_LIST" \
  --epochs 24 --trials 3 --queue-depth 6 --prover-threads 8 \
  --out "results/pipeline/$TAG" --work "out/$TAG-runs"
