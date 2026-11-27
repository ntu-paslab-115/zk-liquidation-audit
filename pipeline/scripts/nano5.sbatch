#!/usr/bin/env bash
#SBATCH --job-name=zkla-pipeline
#SBATCH --account=ACD115218
#SBATCH --partition=dev
#SBATCH --nodes=1
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=16
#SBATCH --mem=16G
#SBATCH --gres=gpu:2
#SBATCH --time=00:01:50
#SBATCH --output=zkla-pipeline-%j.log
# Course rules: dev only, <=2 GPUs, <=6 minutes; never salloc.
# This job's hard cap: 2 GPUs * 110 seconds * 50 SU/GPU-hour = 3.056 SU.
# Compile on the login node FIRST; copy prepared keys and inputs from local storage.
# Submit once from the prepared project directory. Never use job arrays or retry loops.
set -euo pipefail
cd "${SLURM_SUBMIT_DIR:?submit from prepared project root}"
module load gcc/11.5.0 cuda/12.4
export PATH="$PWD/.python/bin:$PWD/.cmake/bin:$PWD/.go/bin:$PATH"
export ICI_PREFIX="$PWD/out/icicle-install"
export LD_LIBRARY_PATH="$ICI_PREFIX/lib:$ICI_PREFIX/lib/backend/bn254/cuda:$ICI_PREFIX/lib/backend/cuda${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export ICICLE_BACKEND_INSTALL_DIR="$ICI_PREFIX/lib/backend"
export PYTHONUNBUFFERED=1
# Running workload code is allowed only inside Slurm. This driver submits no jobs.
srun --ntasks=1 "$PWD/.python/bin/python3.12" pipeline/scripts/nano5_measure.py
