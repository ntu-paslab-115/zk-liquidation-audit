#!/usr/bin/env bash
#SBATCH --job-name=zkla-long
#SBATCH --account=ACD115218
#SBATCH --partition=dev
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=24
#SBATCH --mem=64G
#SBATCH --gres=gpu:2
#SBATCH --time=00:04:00
#SBATCH --output=zkla-long-%j.log
set -euo pipefail
cd "${SLURM_SUBMIT_DIR:?}"
module load gcc/11.5.0 cuda/12.4
export PATH="$PWD/.python/bin:$PWD/.cmake/bin:$PWD/.go/bin:$PATH"
export CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
export ICI_PREFIX="$PWD/out/icicle-install"
source pipeline/prover/env_icicle.sh
export PYTHONUNBUFFERED=1 ZKLA_SLURM_DEVICE_FILES=1
# Independent long-batch confirmation, six predeclared pairs and one comparison.
# Maximum charge 6.6667 SU. No automatic retries. Check the session budget first.
timeout --kill-after=3s 232s srun --ntasks=1 "$PWD/.python/bin/python3.12" pipeline/scripts/three_way.py \
  out/epochs-1024/*.json --keys out/keys-1024 --trials 6 --epochs 128 --seed 20261130 \
  --single-provers 8 --dual-provers-per-gpu 8 --gpu-safety async --queue-depth 48 \
  --timeout 110 --cuda-wait sleep --cpu-policy shared --worker-threads 2 \
  --shared-pool --system-scaling --system-cpus 24 --system-provers-per-gpu 8 \
  --system-cpu-placement per-gpu --system-only --out "out/scaling-long-${SLURM_JOB_ID}"
