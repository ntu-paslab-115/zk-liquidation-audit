#!/usr/bin/env bash
#SBATCH --job-name=zkla-scale
#SBATCH --account=ACD115218
#SBATCH --partition=dev
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=24
#SBATCH --mem=80G
#SBATCH --gres=gpu:2
#SBATCH --time=00:06:00
#SBATCH --output=zkla-scale-%j.log
set -euo pipefail
cd "${SLURM_SUBMIT_DIR:?}"
module load gcc/11.5.0 cuda/12.4
export PATH="$PWD/.python/bin:$PWD/.cmake/bin:$PWD/.go/bin:$PATH"
export CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
export ICI_PREFIX="$PWD/out/icicle-install"
source pipeline/prover/env_icicle.sh
export PYTHONUNBUFFERED=1
export ZKLA_SLURM_DEVICE_FILES=1
# One allocation, no automatic retries: at most 10 SU (2 GPUs * 6 min * 50 SU/h).
# Nano 5 allows at most 12 CPUs per allocated GPU. Include a 12-CPU single-GPU
# control as well as the original 16-CPU single-GPU denominator.
timeout --kill-after=3s 350s srun --ntasks=1 "$PWD/.python/bin/python3.12" pipeline/scripts/three_way.py \
  out/epochs-1024/*.json --keys out/keys-1024 --trials 8 --epochs 48 --seed 20261129 \
  --single-provers 8 --dual-provers-per-gpu 12 --gpu-safety async --queue-depth 48 \
  --timeout 120 --cuda-wait sleep --cpu-policy shared --worker-threads 2 \
  --shared-pool --system-scaling --system-provers-per-gpu 8 --system-cpu-placement per-gpu \
  --system-cpus 24 --balanced-cpu-control \
  --scaling-only --out "out/scaling-${SLURM_JOB_ID}"
