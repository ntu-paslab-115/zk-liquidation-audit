#!/usr/bin/env bash
#SBATCH --job-name=zkla-paired
#SBATCH --account=ACD115218
#SBATCH --partition=dev
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=16
#SBATCH --mem=24G
#SBATCH --gres=gpu:2
#SBATCH --time=00:03:00
#SBATCH --output=zkla-paired-%j.log
# One submission, at most 5 SU; no automatic resubmission or significance-based early stopping.
set -euo pipefail
cd "${SLURM_SUBMIT_DIR:?}"
module load gcc/11.5.0 cuda/12.4
export PATH="$PWD/.python/bin:$PWD/.cmake/bin:$PWD/.go/bin:$PATH"
export CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
export ICI_PREFIX="$PWD/out/icicle-install"
source pipeline/prover/env_icicle.sh
export PYTHONUNBUFFERED=1
# Reuse all resident workers throughout all 10 pairs; setup/warmup recorded separately.
srun --ntasks=1 "$PWD/.python/bin/python3.12" pipeline/scripts/paired_benchmark.py \
  out/epochs-1024/*.json --keys out/keys-1024 --gpus 0,1 --pairs 10 --epochs 12 \
  --threads 16 --out "out/nano5-paired-${SLURM_JOB_ID}"
