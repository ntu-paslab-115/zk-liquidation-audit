#!/usr/bin/env bash
#SBATCH --job-name=zkla-smoke
#SBATCH --account=ACD115218
#SBATCH --partition=dev
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=16
#SBATCH --mem=16G
#SBATCH --gres=gpu:2
#SBATCH --time=00:01:00
#SBATCH --output=zkla-smoke-%j.log
# Slurm rounds sub-minute limits upward. Bound the workload separately to 12s;
# account for allocation/setup/teardown too when reporting actual SU.
set -euo pipefail
cd "${SLURM_SUBMIT_DIR:?}"
module load gcc/11.5.0 cuda/12.4
export PATH="$PWD/.python/bin:$PWD/.cmake/bin:$PWD/.go/bin:$PATH"
export CUDA_HOME="$(dirname "$(dirname "$(command -v nvcc)")")"
export ICI_PREFIX="$PWD/out/icicle-install"
source pipeline/prover/env_icicle.sh
export PYTHONUNBUFFERED=1
# Compatibility smoke only, N=1024 on one of the allocated GPUs; no scaling claim.
timeout --kill-after=1s 12s srun --ntasks=1 "$PWD/.python/bin/python3.12" pipeline/run.py \
  out/epochs-1024/*.json --keys out/keys-1024 --gpus 0 \
  --backend gpu --prover out/pipeline_prover_gpu --epochs 4 --queue-depth 4 \
  --warmup 1 --prover-threads 16 --out "out/nano5-smoke-${SLURM_JOB_ID}"
