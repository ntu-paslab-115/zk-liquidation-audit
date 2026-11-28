#!/usr/bin/env bash
#SBATCH --job-name=zkla-three
#SBATCH --account=ACD115218
#SBATCH --partition=dev
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=16
#SBATCH --mem=32G
#SBATCH --gres=gpu:2
#SBATCH --time=00:03:00
#SBATCH --output=zkla-three-%j.log
set -euo pipefail
cd "${SLURM_SUBMIT_DIR:?}"
module load gcc/11.5.0 cuda/12.4
export PATH="$PWD/.python/bin:$PWD/.cmake/bin:$PWD/.go/bin:$PATH"
export CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
export ICI_PREFIX="$PWD/out/icicle-install"
source pipeline/prover/env_icicle.sh
export PYTHONUNBUFFERED=1
export ZKLA_SLURM_DEVICE_FILES=1
# Four-worker configurations load nine resident keys across the three controls.
# Allow their measured initialization cost; leave time for step cleanup.
timeout --kill-after=3s 172s srun --ntasks=1 "$PWD/.python/bin/python3.12" pipeline/scripts/three_way.py \
  out/epochs-1024/*.json --keys out/keys-1024 --trials 8 --epochs 12 \
  --out "out/three-way-${SLURM_JOB_ID}"
